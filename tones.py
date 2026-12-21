#!/usr/bin/env python
'''Short feedback tones played locally by the assistant.

These are deliberately produced here rather than by the server: they are
acknowledgements, and an acknowledgement that depends on a network round trip
and a browser having the right page open is not an acknowledgement. They also
arrive far sooner than spoken confirmation, which matters when the operator is
flying and cannot look at anything.

Tones are short, non-speech, and shaped with a fade at each end -- an abrupt
start or stop produces an audible click, and a click is exactly the kind of
broadband transient a speech recognizer is most likely to fit to a word.

The microphone is left open while they play. That was measured rather than
assumed: every tone here, fed through the recognizer at -20 to -40 dBFS,
produced no word at all, and a command spoken with a tone mixed over its first
90 ms was still recognized correctly. Muting instead would clip the start of
whatever the operator says next.
'''

import numpy as np
import sounddevice as sd

# the output device's rate, not the recognizer's; 44.1k is the safest default
OUTPUT_RATE = 44100
FADE_MS = 5.0
DEFAULT_VOLUME = 0.25

# the loudest a spoken clip may be levelled to, short of full scale
PEAK_CEILING = 0.95

# How far below the tones speech is played, when no level is set for it. Equal
# RMS is not equal loudness: a tone is one frequency and speech is spread across
# the band the ear is most sensitive in, so speech matched to a tone's RMS is
# heard as louder than the tone. Matching them exactly was too loud, matching
# their peaks was 17 dB too quiet, and 6 dB down from the tones was still too
# loud outdoors. Tuned by ear, not derived: it puts speech at 0.10 against the
# 0.25 tone volume the config file ships with.
SPEECH_HEADROOM_DB = 8.0

# (frequency Hz, duration ms) pairs. Rising for success, falling for failure,
# so the two are told apart by contour rather than by pitch memory. 'ready' has
# three notes where the others have one or two, so it cannot be mistaken for an
# answer to something said -- it is heard once, before anything has been said.
TONE_SHAPES = {
    'wake': [(880, 90)],
    'ok': [(660, 70), (990, 90)],
    'fail': [(500, 80), (350, 120)],
    'ready': [(523, 70), (659, 70), (784, 110)],
}


def _shape(freq, ms, volume):
    n = int(OUTPUT_RATE * ms / 1000.0)
    t = np.arange(n, dtype=np.float32) / OUTPUT_RATE
    wave = np.sin(2.0 * np.pi * freq * t).astype(np.float32)
    fade = max(1, int(OUTPUT_RATE * FADE_MS / 1000.0))
    if n > 2 * fade:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade, dtype=np.float32)))
        wave[:fade] *= ramp
        wave[-fade:] *= ramp[::-1]
    return wave * volume


def build(name, volume=DEFAULT_VOLUME):
    '''Render one named tone to float32 samples at OUTPUT_RATE.'''
    parts = [_shape(freq, ms, volume) for freq, ms in TONE_SHAPES[name]]
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


def duration(name):
    '''Seconds the named tone will take to play.'''
    return sum(ms for _, ms in TONE_SHAPES[name]) / 1000.0


class Tones():
    '''Plays the feedback tones, pre-rendering them once at startup.

    Playback is non-blocking: the listener keeps processing audio while a tone
    sounds, so a tone can never delay recognition of what is said next.
    '''

    def __init__(self, volume=DEFAULT_VOLUME, enabled=True, device=None, speech_volume=None):
        self.enabled = enabled
        self.device = device
        self.volume = volume
        # what say() levels a clip to, as the amplitude of the tone it should be
        # as loud as. Taken from the tone volume unless set, so there is one
        # thing to adjust until speech and tones need to differ
        self.speech_volume = (speech_volume if speech_volume is not None
                              else volume * 10 ** (-SPEECH_HEADROOM_DB / 20.0))
        self.failed = False
        self.samples = {name: build(name, volume) for name in TONE_SHAPES}

    def latency(self):
        """Seconds between audio being queued and being heard, for the open stream.

        Read fresh rather than cached, so changing the output device cannot leave
        a stale figure behind. Zero if there is no stream to ask.
        """
        try:
            return float(sd.get_stream().latency)
        except Exception:
            return 0.0

    def play(self, name):
        """Start the named tone. Returns the seconds until it has finished
        sounding, or 0 if it did not play.

        That is the output latency plus the tone's own length, and the latency is
        not a rounding error: sd.play() queues audio rather than emitting it, and
        the default 'high' setting measured 180 ms on the MME device here --
        longer than the 160 ms 'ok' tone itself. A caller that waited only the
        tone's duration would act before the tone had become audible at all,
        which is exactly what made replies talk over the acknowledgement.
        """
        if not self.enabled or self.failed or name not in self.samples:
            return 0.0
        try:
            sd.play(self.samples[name], OUTPUT_RATE, device=self.device, blocking=False)
        except Exception:
            # a missing or busy output device must not take the assistant down;
            # tones are feedback, and the assistant still works without them
            self.failed = True
            return 0.0
        return self.latency() + duration(name)

    def say(self, samples, rate):
        """Play a clip of speech locally. Returns the seconds until it is done.

        Here rather than through the server for the same reason the tones are:
        the browser drains its speak queue on a heartbeat and only between
        utterances, so a spoken prompt arrives seconds after it was asked for
        and at no predictable moment. That is fine for an answer and useless for
        a question, which has to be heard before there is anything to answer.

        Levelled against the tones, which the operator has already set to
        something they can hear from where they fly. Matched on RMS and not on
        peak: speech is mostly quiet between its peaks where a sine wave is not,
        so a clip whose peak equals a tone's peak carries around a sixth of the
        energy and is far too quiet to make out. Matching the peaks put this
        17 dB below the tones; matching the RMS exactly was then too loud, which
        is what SPEECH_HEADROOM_DB is for.

        The peak is still a hard limit. A gain that would clip is reduced to
        PEAK_CEILING instead, so a loud setting comes out quieter than asked for
        rather than distorted.
        """
        if not self.enabled or self.failed or samples is None or not len(samples):
            return 0.0
        audio = np.asarray(samples, dtype=np.float32)
        rms = float(np.sqrt(np.mean(np.square(audio))))
        peak = float(np.max(np.abs(audio)))
        if rms > 0 and peak > 0:
            # a sine at amplitude v has RMS v / sqrt(2)
            gain = (self.speech_volume / np.sqrt(2.0)) / rms
            audio = audio * min(gain, PEAK_CEILING / peak)
        try:
            sd.play(audio, rate, device=self.device, blocking=False)
        except Exception:
            self.failed = True
            return 0.0
        return self.latency() + len(audio) / float(rate)
