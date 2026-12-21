#!/usr/bin/env python
'''Wake-phrase detection for the RotorHazard voice assistant.

Shared by the test programs. Listens for "hey rotor hazard" with a Vosk
grammar-constrained recognizer and yields the phrases it recognizes.

A Vosk grammar restricts the vocabulary but still allows any sequence of the
allowed words, and its [unk] token is poorly calibrated, so noise can be fitted
to a real word rather than rejected. Several defences live here so that anything
built on top gets them for free:

  - the endpoint is decided from the audio level, not by Vosk. Its endpointer
    can stall for seconds after a noisy run, and its partial result cannot be
    trusted instead: the partial speculatively completes a grammar phrase, so
    "hey there" reads as "hey rotor hazard" for over a second before settling
    back to "hey rotor"
  - the tail of a phrase that just fired is ignored
  - matched words are checked against their own audio and dropped if too short
    or too quiet to be speech
  - an optional level gate, with pre-roll so it cannot clip the start of a word
'''

import collections
import glob
import json
import math
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
BLOCK_MS = 250
WAKE_PHRASE = 'hey rotor hazard'
NAME_PHRASE = 'rotor hazard'
PHRASE_WORDS = ('hey', 'rotor', 'hazard')

# What "hey" comes out as when its /h/ is lost. Outdoors, with a pilot whose
# spoken form is "e t" in the heat, the wake phrase arrived as "e rotor hazard"
# ten times across the logs -- every one a real attempt, retried seconds later,
# and never once produced by noise. "e" was simply the nearest thing the grammar
# offered; what is actually left of "hey" without its /h/ is the vowel of "hay",
# which is "a", so that is offered too. Each variant is put in the grammar as a
# whole phrase, so the sound has somewhere to land in every heat and not only
# when that pilot is seated, and is accepted as the wake phrase it was meant to
# be. The log marks which one fired.
#
# As phrases and not as words: the grammar compiles to a bigram over its words,
# so a bare "e" entry would make "e" likely anywhere -- which is what an early
# version did, and it was decoded out of noise 33 times in one session. Inside a
# phrase each is likely only in front of "rotor".
HEY_HEARD_AS = ('e', 'a')
WAKE_VARIANTS = tuple('{} {}'.format(w, NAME_PHRASE) for w in HEY_HEARD_AS)

# gate hang time keeps feeding briefly after level drops so Vosk can endpoint
GATE_HANG_BLOCKS = 4
GATE_PREROLL_BLOCKS = 2

# a partial fires before the speaker finishes, so the tail of that same phrase
# lands in the reset recognizer and decodes as a stray word; fragments are
# ignored for this long afterwards, while real phrases still report normally.
# Not after the wake phrase alone or an unfinished command: what follows those
# is the command, and "again" one second after "hey rotor hazard" was dropped.
TAIL_SUPPRESS_BLOCKS = 6

# Measured against real speech on a laptop mic, where command words ran 180-480 ms
# at -18 to -23 dBFS while 75 s of room ambience matched nothing at all. That
# measurement was of command words, and any value near it is far too long for the
# wake phrase: "hey" is a fast monosyllable, and discarding it turns a wake into
# an ignored NAME_ONLY. Indoors it arrives at 90-120 ms; outdoors, where the
# operator clips it against the noise, an 89-minute session measured it at
# 59-60 ms and lost four wake words to a 70 ms threshold. The short words in the
# commands -- can, you, me, tell, lap -- go the same way. The level test is what
# rejects noise fitted to a word; this only rules out what is too brief to be any
# word at all.
MIN_WORD_MS = 45

# The gate rides the measured noise floor rather than sitting at a fixed dBFS,
# because no fixed value suits both rooms this runs in: a quiet room floors near
# -90 dBFS while an outdoor race floors near -50. A margin above the floor is the
# same test in both places.
#
# There was a matching per-word loudness test. It was removed in 1.32.0: once it
# measured the right audio, a field session showed it would have dropped words
# from 10 genuine commands -- "stop" from "stop race", a pilot's name -- and from
# no false trigger, its threshold riding the loudest recent block, which is the
# timer's own speech or a gust.
GATE_MARGIN_DB = 6.0
SPEECH_LEVEL_DB = -20.0

# The endpoint is decided here rather than by Vosk: a phrase is finalized once
# the level falls back to within ENDPOINT_MARGIN_DB of the running noise floor.
# It is deliberately relative, not an absolute dBFS threshold -- speech on a
# laptop mic can sit near -55 dBFS in a quiet room but far higher at a race, and
# a fixed threshold calibrated for one silently truncates every phrase in the
# other. The pending limit is a backstop for a venue whose level never drops.
ENDPOINT_MARGIN_DB = 12.0

# The endpoint margin is capped by the setting above rather than fixed at it,
# because 12 dB is only safe when there is room for it. Measured outdoors, speech
# peaked just 18.7 dB above the floor, so floor+12 sat 6.7 dB under the peaks and
# ordinary dips inside a phrase fell through it: 77 of 87 fragments that session
# were this endpoint firing mid-word. The margin is therefore scaled to the
# measured speech-to-floor gap, and can only ever come out lower than the
# setting -- never more eager to finalize than before.
ENDPOINT_MARGIN_FRACTION = 0.35
ENDPOINT_MARGIN_MIN_DB = 3.0
ENDPOINT_QUIET_BLOCKS = 2

# How long to keep waiting when what has been heard so far is not yet a whole
# utterance. Half a second of quiet is plenty once a command is complete, but it
# is shorter than an ordinary mid-sentence pause, so applying it unconditionally
# finalizes a truncated phrase while the speaker is still talking -- and the
# fail tone then interrupts them. Which of the two applies is decided by the
# is_complete predicate the caller supplies.
ENDPOINT_QUIET_BLOCKS_UNMATCHED = 4
ENDPOINT_MAX_PENDING_BLOCKS = 20

# A complete command also ends once the partial has stopped changing for this
# many blocks, however loud the room still is. Wind, other people or the timer
# kept the level above the endpoint threshold after 15 of 53 commands one
# session, and each then waited for Vosk's own one-second rule. Noise adds only
# [unk] to the partial, which is ignored here; more speech adds words. The wake
# phrase alone is left to the level, since a command usually follows it. One
# block is enough: the partial already trails the audio by about half a second,
# and a command that more words could change is not complete, so is not ended.
ENDPOINT_STABLE_BLOCKS = 1
NOISE_FLOOR_BLOCKS = 240
NOISE_FLOOR_PERCENTILE = 20

# a sample at or above this is counted as clipping: at, or a limiter's hair below, full scale
CLIP_DB = -1.0
CLIP_SAMPLE = int(32768 * 10 ** (CLIP_DB / 20.0))
# the level reported for a block with no signal: digital silence, or as good as
SILENCE_DB = -99.0

# Vosk log levels: 0 information, -1 warnings, -2 errors; each shows that and worse
VOSK_LOG_LEVEL = -1
VOSK_LOG_LEVEL_SPK_LOAD = -2

TAG_WAKE = 'WAKE'
# the name without the "hey". Ignored by the assistant, except where the
# recognizer had the whole phrase in a partial and lost it at the final, which
# _emit() turns back into a wake. A variant of the whole phrase (WAKE_VARIANTS)
# is not this: it is rewritten to the wake phrase before it is classified.
TAG_NAME_ONLY = 'NAME_ONLY'
TAG_FRAGMENT = 'FRAGMENT'
TAG_OTHER = 'OTHER'

Detection = collections.namedtuple('Detection', 'tag text via level result promoted')


def find_model(explicit, models_dir):
    '''Resolve the Vosk model directory, preferring an explicit path.'''
    if explicit:
        if not os.path.isdir(explicit):
            sys.exit("Model directory not found: {}".format(explicit))
        return explicit
    found = [p for p in sorted(glob.glob(os.path.join(models_dir, 'vosk-model*'))) if os.path.isdir(p)]
    if not found:
        sys.exit("No model found in {}. Run get_model.py first, or pass --model.".format(models_dir))
    # prefer the larger lgraph model when both are present
    lgraph = [p for p in found if 'lgraph' in os.path.basename(p)]
    return lgraph[0] if lgraph else found[0]


def list_devices():
    print('Input devices:')
    for idx, dev in enumerate(sd.query_devices()):
        if dev['max_input_channels'] > 0:
            print('  {:>3}  {:<58}  ch={} sr={}'.format(
                idx, dev['name'][:58], dev['max_input_channels'], int(dev['default_samplerate'])))
    print('\nThe built-in laptop mic is usually the "Microphone Array" entry.')


def pick_capture_rate(device):
    '''Return a capture rate the device accepts, preferring the model rate so no resampling is needed.'''
    info = sd.query_devices(device if device is not None else sd.default.device[0])
    native = int(info['default_samplerate'])
    for rate in [SAMPLE_RATE, native]:
        try:
            sd.check_input_settings(device=device, samplerate=rate, channels=1, dtype='int16')
            return rate
        except Exception:
            continue
    sys.exit('Device accepts neither {} Hz nor its native {} Hz as mono 16-bit input.'.format(
        SAMPLE_RATE, native))


def make_resampler(src_rate):
    '''Return a function converting int16 blocks from src_rate to the model rate, or None if unneeded.'''
    if src_rate == SAMPLE_RATE:
        return None
    try:
        from scipy.signal import resample_poly
    except ImportError:
        sys.exit('Capturing at {} Hz needs scipy for resampling. Install scipy, or pick a device '
                 'that supports {} Hz (see --list-devices).'.format(src_rate, SAMPLE_RATE))
    from math import gcd
    divisor = gcd(src_rate, SAMPLE_RATE)
    up, down = SAMPLE_RATE // divisor, src_rate // divisor

    def convert(samples):
        out = resample_poly(samples.astype(np.float32), up, down)
        return np.clip(out, -32768, 32767).astype(np.int16)

    return convert


def dbfs(samples):
    '''Return RMS level of int16 samples in dBFS, floored at SILENCE_DB.'''
    if samples.size == 0:
        return SILENCE_DB
    rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float64)))))
    if rms < 1.0:
        return SILENCE_DB
    return 20.0 * np.log10(rms / 32768.0)


def normalize_wake(text):
    '''Rewrite a heard variant of the wake phrase as the wake phrase itself.

    Word by word rather than by substring, so that "hey rotor hazard" -- whose
    "hey" ends in a letter that is not one of the variants -- can never be
    touched, and so that a variant word is only replaced when the name follows
    it immediately.
    '''
    words = text.split()
    name = NAME_PHRASE.split()
    out = []
    i = 0
    while i < len(words):
        if (words[i] in HEY_HEARD_AS and words[i + 1:i + 1 + len(name)] == name):
            out.append(WAKE_PHRASE.split()[0])
        else:
            out.append(words[i])
        i += 1
    return ' '.join(out)


def classify(text):
    '''Map recognized text to a report tag, requiring phrase adjacency for a wake.'''
    if not text:
        return None
    # the unknown token is dropped so it cannot break adjacency of the real words
    words = [w for w in normalize_wake(text).split() if w != '[unk]']
    if not words:
        return None
    joined = ' '.join(words)
    if WAKE_PHRASE in joined:
        return TAG_WAKE
    if NAME_PHRASE in joined:
        return TAG_NAME_ONLY
    if any(w in PHRASE_WORDS for w in words):
        return TAG_FRAGMENT
    return TAG_OTHER


def format_words(result):
    '''Render per-word confidences from a Vosk result, if present.'''
    parts = result.get('result') or []
    if not parts:
        return ''
    return '  ' + ' '.join('{}:{:.2f}'.format(p.get('word', '?'), p.get('conf', 0.0)) for p in parts)


def min_conf(result):
    parts = result.get('result') or []
    if not parts:
        return None
    return min(p.get('conf', 0.0) for p in parts)


# Everything the speech engine needs arrives in the environment, so the script
# itself is a constant. Interpolating Python values into PowerShell means
# escaping its braces and quoting its strings, and a callsign is exactly the kind
# of text that eventually contains an apostrophe.
_TTS_SCRIPT = (
    'Add-Type -AssemblyName System.Speech; '
    '$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo('
    '[int]$env:RH_TTS_RATE, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, '
    '[System.Speech.AudioFormat.AudioChannel]::Mono); '
    '$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
    '$s.Rate = [int]$env:RH_TTS_SPEED; '
    'if ($env:RH_TTS_VOICE) { '
    '  $v = $s.GetInstalledVoices() | Where-Object { '
    '    $_.VoiceInfo.Name -like ("*" + $env:RH_TTS_VOICE + "*") } | Select-Object -First 1; '
    '  if ($v) { $s.SelectVoice($v.VoiceInfo.Name) } } '
    '$i = 0; '
    'foreach ($line in [System.IO.File]::ReadAllLines('
    '$env:RH_TTS_LIST, [System.Text.Encoding]::UTF8)) { '
    '  $out = Join-Path $env:RH_TTS_DIR ([string]$i + ".wav"); '
    '  try { $s.SetOutputToWaveFile($out, $fmt); $s.Speak($line); } '
    '  catch { } '
    '  finally { $s.SetOutputToNull(); } '
    '  $i = $i + 1; '
    '} '
    '$s.Dispose()')


def synth_many(texts, level_db=SPEECH_LEVEL_DB, lead_sec=1.0, tail_sec=1.5, rate=0,
               voice=None):
    '''Synthesize several phrases in one run of the speech engine.

    One process for the whole batch rather than one per phrase. The cost is
    dominated by starting PowerShell and JIT-loading System.Speech, about a
    second each, so twenty names cost twenty seconds of startup and a fraction of
    a second of speech. The phrases go through a file rather than the command
    line, which keeps quoting and encoding out of the picture entirely.

    voice is matched against the installed voices as a substring, so 'zira' finds
    'Microsoft Zira Desktop' without having to know the full name, which differs
    between Windows versions. A name that matches nothing leaves the engine's
    default in place rather than failing: the wrong voice still says the words.

    Returns a list matching texts, with None where a phrase would not speak. One
    unpronounceable name must not cost the whole batch, so each is spoken inside
    its own try and the results are judged by which files appeared.
    '''
    if not sys.platform.startswith('win'):
        raise RuntimeError('speech synthesis uses the Windows speech engine and needs Windows')
    work = tempfile.mkdtemp(prefix='rh_say_')
    list_path = os.path.join(work, 'phrases.txt')
    try:
        with open(list_path, 'w', encoding='utf-8', newline='\n') as fh:
            for text in texts:
                fh.write(' '.join(str(text).split()) + '\n')
        # SAPI's Rate is -10..10 with 0 normal; the scale is roughly geometric,
        # so the value meaning "50% faster" was measured rather than assumed
        env = dict(os.environ, RH_TTS_LIST=list_path, RH_TTS_DIR=work,
                   RH_TTS_RATE=str(SAMPLE_RATE), RH_TTS_SPEED=str(int(rate)),
                   RH_TTS_VOICE=voice or '')
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', _TTS_SCRIPT],
            env=env, capture_output=True, text=True)
        out = []
        for index in range(len(texts)):
            path = os.path.join(work, '{}.wav'.format(index))
            if not os.path.exists(path):
                out.append(None)
                continue
            wf = wave.open(path, 'rb')
            try:
                speech = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
            finally:
                wf.close()
            out.append(_pad_and_level(speech, level_db, lead_sec, tail_sec))
        if not any(s is not None for s in out) and texts:
            raise RuntimeError('speech synthesis failed: {}'.format(
                (proc.stderr or proc.stdout or 'no output').strip()[:200]))
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _pad_and_level(speech, level_db, lead_sec, tail_sec):
    '''Scale to a realistic microphone level and pad with silence at both ends.

    The engine outputs near full scale, which no microphone does, and a phrase
    that starts at sample zero never shows the recognizer the quiet-speech-quiet
    pattern it endpoints on.
    '''
    current = dbfs(speech)
    if current > -99.0:
        speech = np.clip(speech.astype(np.float64) * (10.0 ** ((level_db - current) / 20.0)),
                         -32768, 32767).astype(np.int16)
    lead = np.zeros(int(lead_sec * SAMPLE_RATE), dtype=np.int16)
    tail = np.zeros(int(tail_sec * SAMPLE_RATE), dtype=np.int16)
    return np.concatenate([lead, speech, tail])


def synth_speech(text, level_db=SPEECH_LEVEL_DB, lead_sec=1.0, tail_sec=1.5, rate=0,
                 voice=None):
    '''Synthesize one phrase to 16 kHz mono samples using the Windows speech engine.

    Used to inject a spoken phrase into the pipeline for testing. The audio goes
    through the same recognizer path as the microphone, so the grammar, word
    filtering and gate are all exercised for real rather than bypassed.
    '''
    samples = synth_many([text], level_db, lead_sec, tail_sec, rate, voice)[0]
    if samples is None:
        raise RuntimeError('speech synthesis failed for {!r}'.format(text))
    return samples


def filter_words(result, min_ms):
    '''Drop matched words that are too short, returning surviving text and rejects.

    Filtering words rather than whole results means a genuine phrase still reports
    when every one of its words holds up.
    '''
    parts = result.get('result') or []
    if not parts:
        return result.get('text', ''), []
    kept, rejected = [], []
    for p in parts:
        word = p.get('word', '')
        if word == '[unk]':
            continue
        dur_ms = (p.get('end', 0.0) - p.get('start', 0.0)) * 1000.0
        if dur_ms < min_ms:
            rejected.append('{}(short {:.0f}ms)'.format(word, dur_ms))
        else:
            kept.append(word)
    return ' '.join(kept), rejected


def ends_with_name(heard):
    '''Whether heard is the wake phrase or the name with nothing after it, with
    or without words before: then the command is still to come.'''
    return heard == NAME_PHRASE or heard.endswith(' ' + NAME_PHRASE)


class Gate():
    '''Level gate with pre-roll, so opening the gate does not clip the start of a phrase.

    feed() returns the blocks to pass to the recognizer and a one-character state
    for the status line: '>' open, '.' hanging on after level dropped, '-' closed.
    A True flush flag means the caller should finalize the pending utterance.
    '''

    def __init__(self, threshold):
        self.threshold = threshold
        self.preroll = collections.deque(maxlen=GATE_PREROLL_BLOCKS)
        self.hold = 0

    def feed(self, block, level):
        if self.threshold is None:
            return [block], ' ', False
        if level >= self.threshold:
            blocks = list(self.preroll) + [block] if self.hold == 0 else [block]
            self.preroll.clear()
            self.hold = GATE_HANG_BLOCKS
            return blocks, '>', False
        if self.hold > 0:
            self.hold -= 1
            return [block], '.', self.hold == 0
        self.preroll.append(block)
        return [], '-', False


class WakeListener():
    '''Detects the wake phrase on a microphone or a wav file.

    listen() yields a Detection for every phrase that survives filtering.
    is_complete(partial) tells it whether what has been heard is already a whole
    utterance, which decides how long a pause is allowed before finalizing.
    Callbacks report things that are not detections: on_tick(level, partial,
    gate_state, tick) fires every block for a status display, on_reject(via, why)
    fires when words are discarded, on_audio_status(status) on stream trouble.
    '''

    def __init__(self, model_path, device=None, rate=None, gate=None,
                 min_word_ms=MIN_WORD_MS, gate_margin_db=GATE_MARGIN_DB,
                 endpoint_margin_db=ENDPOINT_MARGIN_DB, extra_vocab=(),
                 is_complete=None, spk_model_path=None,
                 on_reject=None, on_tick=None, on_audio_status=None):
        from vosk import Model, KaldiRecognizer, SetLogLevel, SpkModel
        SetLogLevel(VOSK_LOG_LEVEL)
        self.model_path = model_path
        self.device = device
        self.min_word_ms = min_word_ms
        self.gate_margin_db = gate_margin_db
        self.endpoint_margin_db = endpoint_margin_db
        # is_complete(partial) -> bool, asked only how long to keep waiting and
        # never for the answer itself. A partial under a grammar speculatively
        # completes a listed phrase before the audio supports it, so a wrong True
        # costs no more than the old timing and a wrong False only waits longer.
        self.is_complete = is_complete
        self.on_reject = on_reject
        self.on_tick = on_tick
        self.on_audio_status = on_audio_status
        # command words are added as single-word entries; a Vosk grammar allows any
        # sequence of the listed phrases, so this lets one utterance carry the wake
        # phrase and a command together
        self.grammar = json.dumps([WAKE_PHRASE, NAME_PHRASE] + list(WAKE_VARIANTS)
                                  + sorted(set(extra_vocab)) + ['[unk]'])
        self._model = Model(model_path)
        # the loaded model, so a caller can decode with it without loading a second
        self.model = self._model
        self.rec = KaldiRecognizer(self._model, SAMPLE_RATE, self.grammar)
        self.rec.SetWords(True)
        # With a speaker model attached every final result also carries 'spk',
        # a vector describing the voice, and 'spk_frames', how much audio it
        # was made from. Both pass through untouched in Detection.result; what
        # to make of them is the caller's business. The grammar does not
        # interfere: the vector is computed from the audio, not the words.
        self.spk_model = None
        if spk_model_path:
            # the speaker model warns on load about its unused output layers;
            # warnings are hidden for the load only, errors still show
            SetLogLevel(VOSK_LOG_LEVEL_SPK_LOAD)
            try:
                self.spk_model = SpkModel(spk_model_path)
            finally:
                SetLogLevel(VOSK_LOG_LEVEL)
        if self.spk_model is not None:
            self.rec.SetSpkModel(self.spk_model)
        self.gate_db = gate
        self.gate = Gate(gate)
        self.tail_suppress = 0
        self.quiet_blocks = 0
        self.pending_blocks = 0
        # blocks the partial's words have been the same, and what they were
        self.stable_blocks = 0
        self.last_partial = ''
        # whether the wake phrase has appeared in a partial of the utterance being
        # decoded now; see _emit
        self.wake_in_partial = False
        self.levels = collections.deque(maxlen=NOISE_FLOOR_BLOCKS)
        self.noise_floor = -99.0
        self.endpoint_threshold = -99.0 + ENDPOINT_MARGIN_DB
        self.tick = 0
        self.mute_blocks = 0
        # whether audio of the utterance being decoded now was fed while muted
        self.heard_muted = False
        # samples fed to the recognizer since it was created: the clock its word
        # times run on, across results and Resets alike
        self.fed_samples = 0
        self.clipped_at = None
        self.peak_db = SILENCE_DB
        self.capture_rate = rate or pick_capture_rate(device)
        self.resampler = make_resampler(self.capture_rate)
        self.block_size = int(BLOCK_MS * self.capture_rate / 1000)
        index = device if device is not None else sd.default.device[0]
        info = sd.query_devices(index)
        # MME truncates device names to 31 chars, so the host API keeps it identifiable
        self.device_name = '{} [{}, index {}]'.format(
            info['name'].strip(), sd.query_hostapis(info['hostapi'])['name'], index)

    @property
    def speech_peak(self):
        '''The loudest block recently heard, standing in for the operator's voice.

        A single loud transient sets this for the length of the window, which is
        the known weakness of using a maximum; it is shared by everything that
        needs a speech level so that improving it is one change rather than
        several.
        '''
        return max(self.levels) if self.levels else self.noise_floor

    @property
    def endpoint_margin(self):
        """dB above the noise floor at which a phrase is treated as finished.

        A share of the gap between the floor and the loud end of what has
        recently been heard, capped by the configured margin and floored so it
        cannot collapse to nothing. In a quiet room the gap is enormous, the cap
        applies, and this is exactly the fixed value it has always been.
        """
        if not self.levels:
            return self.endpoint_margin_db
        # the loudest block in the window, not a percentile: speech occupies a
        # couple of seconds of a sixty-second window, so any percentile still
        # reads as silence. The maximum includes the phrase being spoken right
        # now, which is the one whose endpoint is about to be decided.
        headroom = self.speech_peak - self.noise_floor
        return max(ENDPOINT_MARGIN_MIN_DB,
                   min(self.endpoint_margin_db, headroom * ENDPOINT_MARGIN_FRACTION))

    @property
    def gate_threshold(self):
        """Level below which audio is not fed to the recognizer, None for open.

        An explicit gate level is an absolute override and wins outright, for
        anyone who has already calibrated one. Otherwise the gate rides the noise
        floor, which is the only way a single setting can suit a quiet room and
        an outdoor race. During the first couple of seconds the floor is still
        its -99 starting value, which leaves the gate wide open -- the safe
        direction, since a gate that is too high is heard as total deafness.
        """
        if self.gate_db is not None:
            return self.gate_db
        if self.gate_margin_db is None:
            return None
        return self.noise_floor + self.gate_margin_db

    def set_vocabulary(self, extra_vocab):
        """Replace the words the grammar allows. True if anything changed.

        SetGrammar rather than a new recognizer: the model stays loaded either
        way, but rebuilding throws away whatever is part-decoded, and the heat
        this is called for can change while someone is mid-sentence.
        """
        grammar = json.dumps(
            [WAKE_PHRASE, NAME_PHRASE] + list(WAKE_VARIANTS) + sorted(set(extra_vocab)) + ['[unk]'])
        if grammar == self.grammar:
            return False
        # Reset first, always. Vosk refuses SetGrammar on a recognizer that has
        # been fed audio without being finalized, and it does not raise: it logs
        # "Can't add speaker model to already running recognizer" and aborts the
        # process, so there is nothing to catch. Reset returns it to the state
        # SetGrammar accepts, at the cost of whatever was part-decoded -- which
        # is why callers should still only do this between utterances.
        self.grammar = grammar
        self.rec.Reset()
        self.rec.SetGrammar(grammar)
        self._reset()
        return True

    def clip_age(self):
        '''Seconds since a block last reached CLIP_DB, or None if none has.'''
        return None if self.clipped_at is None else time.monotonic() - self.clipped_at

    def mute(self, seconds):
        '''Mark this much audio as heard over a spoken reply.

        It is still decoded, and a Detection with any of it has 'muted' set in
        its result, for the caller to drop unless it has the wake phrase.

        Counted in blocks of audio rather than wall-clock time. For a live
        microphone the two are the same, but a wav replayed faster than realtime
        would otherwise have most of the file swallowed by one short mute.
        '''
        blocks = int(math.ceil(seconds / (BLOCK_MS / 1000.0)))
        self.mute_blocks = max(self.mute_blocks, blocks)

    @property
    def muted(self):
        return self.mute_blocks > 0

    def _expects_more(self, found):
        '''Whether what comes straight after this detection is meant to be heard:
        the wake phrase or the name alone, or a command not yet complete. Those
        are followed by the rest of the command, not by the tail of this one.'''
        if found.tag not in (TAG_WAKE, TAG_NAME_ONLY):
            return False
        heard = ' '.join(w for w in found.text.split() if w != '[unk]')
        if ends_with_name(heard):
            return True
        return self.is_complete is not None and not self.is_complete(found.text)

    def _reset(self):
        self.rec.Reset()
        self.pending_blocks = 0
        self.stable_blocks = 0
        self.last_partial = ''
        self.wake_in_partial = False
        self.heard_muted = False

    def _mic_blocks(self, seconds):
        audio_q = queue.Queue()

        def callback(indata, frames, time_info, status):
            if status and self.on_audio_status:
                self.on_audio_status(status)
            audio_q.put(bytes(indata))

        started = time.monotonic()
        with sd.RawInputStream(samplerate=self.capture_rate, blocksize=self.block_size,
                               device=self.device, dtype='int16', channels=1, callback=callback):
            while True:
                if seconds and (time.monotonic() - started) >= seconds:
                    return
                try:
                    yield audio_q.get(timeout=0.5)
                except queue.Empty:
                    continue

    def _wav_blocks(self, path, realtime):
        '''Replay a 16 kHz mono wav, for deterministic testing without a microphone.'''
        wf = wave.open(path, 'rb')
        try:
            if wf.getframerate() != SAMPLE_RATE or wf.getnchannels() != 1:
                raise ValueError('wav must be {} Hz mono'.format(SAMPLE_RATE))
            samples = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        finally:
            wf.close()
        for block in self._buffer_blocks(samples, realtime):
            yield block

    def _buffer_blocks(self, samples, realtime):
        '''Feed samples already in memory, block by block, as if they came from the mic.'''
        size = int(BLOCK_MS * SAMPLE_RATE / 1000)
        for start in range(0, samples.size - size + 1, size):
            if realtime:
                time.sleep(BLOCK_MS / 1000.0)
            yield samples[start:start + size].tobytes()

    def _socket_blocks(self, port):
        '''Take audio from a local TCP connection instead of the microphone.

        Used by the voice simulator so phrases can be tested while wearing
        headphones, where nothing the test program plays would reach the mic.
        The sender is expected to stream continuously in real time, silence
        included, so that levels, the noise floor and endpointing all behave
        exactly as they do on a live microphone.
        '''
        size = int(BLOCK_MS * SAMPLE_RATE / 1000) * 2
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(('127.0.0.1', port))
            srv.listen(1)
            conn, _ = srv.accept()
            try:
                buf = b''
                while True:
                    while len(buf) < size:
                        chunk = conn.recv(size - len(buf))
                        if not chunk:
                            return
                        buf += chunk
                    yield buf[:size]
                    buf = buf[size:]
            finally:
                conn.close()
        finally:
            srv.close()

    def _emit(self, result, via, level):
        '''Filter a result and turn it into a Detection, or None.

        The Detection's result also carries 'tail', the seconds between the last
        word and the end of the utterance, and 'unk', how many words were heard
        as unknown -- which say whether an utterance was cut off after a pause
        or a word in it went unrecognized -- and 'muted', whether any of its
        audio was fed while the microphone was muted for a reply.
        '''
        words = result.get('result') or []
        timing = {'muted': self.heard_muted}
        self.heard_muted = False
        if words:
            timing['tail'] = round(self.fed_samples / float(SAMPLE_RATE) - words[-1].get('end', 0.0), 2)
            timing['unk'] = sum(1 for w in words if w.get('word') == '[unk]')
        text, rejected = filter_words(result, self.min_word_ms)
        # reported whatever is left, because a word dropped from a phrase that
        # still classifies is the failure worth seeing: losing "hey" turns a wake
        # into a NAME_ONLY that is silently ignored, and reporting only the
        # phrases that end up empty hides exactly that case
        if rejected and self.on_reject:
            self.on_reject(via, ' '.join(rejected))
        promoted = None
        heard = normalize_wake(text)
        if heard != text:
            # "e rotor hazard" and the like: the wake phrase with its first word
            # heard as something else. Rewritten so the assistant sees the
            # phrase it knows, and marked with which word it was, so the log
            # shows how often each one happens.
            words = text.split()
            which = [w for w in HEY_HEARD_AS
                     if any(words[i] == w and ' '.join(words[i + 1:i + 3]) == NAME_PHRASE
                            for i in range(len(words)))]
            text = heard
            promoted = 'hey heard as ' + '/'.join(which)
        tag = classify(text)
        if tag == TAG_NAME_ONLY and self.wake_in_partial:
            # The decoder had the whole wake phrase a moment ago and dropped the
            # "hey" when it finalized. Measured over 4.6 hours of logs: of 30
            # utterances that came out as the name alone, 9 had been "hey rotor
            # hazard" in a partial of that same utterance. Those are not the
            # operator leaving the word out, they are the recognizer changing its
            # mind, so its earlier answer is taken instead of its later one.
            #
            # Deliberately not the same as accepting the name on its own. This
            # needs the recognizer to have produced the full phrase itself, from
            # this utterance's audio, within the last few blocks -- which nobody
            # saying "RotorHazard" in conversation can cause.
            tag = TAG_WAKE
            promoted = 'hey heard in partial'
            # so the wake phrase is whole for strip_wake() and reads as what was
            # actually said. NAME_ONLY means the full phrase is absent, so there
            # is no earlier occurrence for this to damage.
            text = text.replace(NAME_PHRASE, WAKE_PHRASE, 1)
        self.wake_in_partial = False
        if not tag:
            return None
        # only stray words are suppressed after a detection; a real phrase still counts
        if self.tail_suppress > 0 and tag in (TAG_FRAGMENT, TAG_OTHER):
            return None
        return Detection(tag, text, via, level, dict(result, text=text, **timing), promoted)

    def listen(self, seconds=None, wav=None, samples=None, realtime=False, port=None):
        '''Yield a Detection for each recognized phrase until the source ends.

        Audio comes from the microphone unless wav, samples or port is given;
        all of those take the same path through the recognizer, so nothing is
        bypassed and a test exercises the real detection logic.
        '''
        if samples is not None:
            source = self._buffer_blocks(samples, realtime)
        elif wav:
            source = self._wav_blocks(wav, realtime)
        elif port:
            source = self._socket_blocks(port)
        else:
            source = self._mic_blocks(seconds)
        # only the microphone captures at the device rate; the other sources are at the model rate
        from_mic = samples is None and not wav and not port
        for data in source:
            block = np.frombuffer(data, dtype=np.int16)
            level = dbfs(block)
            peak = int(np.abs(block.astype(np.int32)).max()) if block.size else 0
            self.peak_db = 20.0 * np.log10(peak / 32768.0) if peak >= 1 else SILENCE_DB
            if peak >= CLIP_SAMPLE:
                self.clipped_at = time.monotonic()
            self.tick += 1
            if self.resampler is not None and from_mic:
                data = self.resampler(block).tobytes()

            # while muted the audio is still decoded, so a wake phrase said over
            # the end of a reply is heard whole; the utterance is marked as heard
            # over the reply, and the caller drops it unless it has the wake phrase
            muted = self.muted
            if muted:
                self.mute_blocks -= 1

            # re-read each block: the floor moves, so the gate must move with it.
            # One block behind, because the floor is updated further down -- 250 ms
            # of lag against a figure averaged over a minute.
            self.gate.threshold = self.gate_threshold
            blocks, gate_state, flush = self.gate.feed(data, level)
            for chunk in blocks:
                if muted:
                    self.heard_muted = True
                self.fed_samples += len(chunk) // 2
                if self.rec.AcceptWaveform(chunk):
                    found = self._emit(json.loads(self.rec.Result()), 'final', level)
                    if found:
                        yield found
            if flush:
                # the gate closing, not Vosk's end of speech, so told apart in the log
                found = self._emit(json.loads(self.rec.FinalResult()), 'gate', level)
                if found:
                    yield found

            # The endpoint is driven from the audio level rather than left to Vosk.
            # Its endpointer can stall for seconds after a noisy run, but acting on
            # the partial instead is not safe either: the partial speculatively
            # completes a grammar phrase before the audio supports it, so "hey
            # there" reads as "hey rotor hazard" for over a second before settling
            # back to "hey rotor". Forcing the final once speech stops gives the
            # corrected text at essentially the same moment.
            partial = json.loads(self.rec.PartialResult()).get('partial', '')
            # remembered for _emit, which sees the final rather than the partials
            # that led to it. Sticky until the utterance ends, because the phrase
            # can appear in one partial and be gone from the next.
            if WAKE_PHRASE in normalize_wake(partial):
                self.wake_in_partial = True
            # the reply is left out of the floor and the speech peak, as before
            if not muted:
                self.levels.append(level)
                if len(self.levels) >= 8:
                    self.noise_floor = float(np.percentile(self.levels, NOISE_FLOOR_PERCENTILE))
            self.endpoint_threshold = self.noise_floor + self.endpoint_margin
            self.quiet_blocks = self.quiet_blocks + 1 if level <= self.endpoint_threshold else 0
            self.pending_blocks = self.pending_blocks + 1 if partial else 0
            # compared without [unk], which is what noise adds to the partial
            heard = ' '.join(w for w in normalize_wake(partial).split() if w != '[unk]')
            self.stable_blocks = self.stable_blocks + 1 if heard and heard == self.last_partial else 0
            self.last_partial = heard
            fired = None
            quiet_needed = ENDPOINT_QUIET_BLOCKS
            complete = self.is_complete(partial) if self.is_complete is not None else None
            if complete is False:
                quiet_needed = ENDPOINT_QUIET_BLOCKS_UNMATCHED
            stable = (complete and self.stable_blocks >= ENDPOINT_STABLE_BLOCKS
                      and not ends_with_name(heard))
            if partial and (self.quiet_blocks >= quiet_needed or stable
                            or self.pending_blocks >= ENDPOINT_MAX_PENDING_BLOCKS):
                via = 'forced' if self.quiet_blocks >= quiet_needed or not stable else 'stable'
                fired = self._emit(json.loads(self.rec.FinalResult()), via, level)
                self.pending_blocks = 0
                self.stable_blocks = 0
                self.last_partial = ''
                partial = ''
                if fired and not self._expects_more(fired):
                    self.tail_suppress = TAIL_SUPPRESS_BLOCKS
            if self.on_tick:
                self.on_tick(level, partial, 'M' if muted else gate_state, self.tick)
            if fired:
                yield fired
            # decremented last so a suppression set this block covers the blocks after it
            if self.tail_suppress > 0:
                self.tail_suppress -= 1
