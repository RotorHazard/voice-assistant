#!/usr/bin/env python
'''Console and logging helpers shared by the assistant and the test programs.

Kept separate so the test programs and the assistant can share a status line and
log format without either importing the other.
'''

import os
import sys
from datetime import datetime

import numpy as np

from wake_listener import (MIN_WORD_MS, SAMPLE_RATE, SILENCE_DB, SPEECH_LEVEL_DB,
                           ENDPOINT_MARGIN_DB, GATE_MARGIN_DB,
                           TAG_NAME_ONLY, TAG_WAKE, synth_speech)

LEVEL_REPORT_SEC = 30

# The meter is drawn from each block's loudest sample on a fixed dBFS scale, as
# the Windows sound meter is, so its length compares directly with that and
# between machines, and the measured noise floor is marked inside it, so how far
# a sound stands above the room shows as well.
METER_MIN_DB = -70.0
METER_MAX_DB = 0.0
METER_WIDTH = 30
# how long the clipping marker stays up after the last clipped block
CLIP_HOLD_SEC = 1.5
SPINNER = '|/-\\'

# escapes are suppressed when output is redirected, so log-style capture stays clean
IS_TTY = sys.stdout.isatty()
C_WAKE = C_NAME = C_DIM = C_OFF = ERASE = ''
if IS_TTY:
    try:
        import colorama
        colorama.just_fix_windows_console()
    except ImportError:
        pass
    C_WAKE = '\033[1;32m'
    C_NAME = '\033[1;33m'
    C_DIM = '\033[2m'
    C_OFF = '\033[0m'
    ERASE = '\r\033[K'


class Logger():
    '''Writes timestamped lines to the log file and optionally the console.'''

    def __init__(self, path):
        self.path = path
        self.fh = open(path, 'a', encoding='utf-8', buffering=1)

    def write(self, tag, text, echo=True):
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
        line = '{}  {:<10} {}'.format(stamp, tag, text)
        self.fh.write(line + '\n')
        if echo:
            color = C_WAKE if tag == TAG_WAKE else (C_NAME if tag == TAG_NAME_ONLY else C_DIM)
            print(ERASE + color + line + C_OFF)

    def close(self):
        self.fh.close()


def meter_line(level, partial, elapsed, tick, gate_state, noise_floor, clip_age=None,
               peak=None):
    '''Build the live status line. Redrawn every block so a quiet room still looks alive.

    The bar is the block's peak (its RMS level when no peak is given) on a fixed
    dBFS scale: '-' up to the noise floor, '#' from the floor to the peak, and
    '.' for the part of the floor the peak is below. Printed beside it are the
    peak, and the RMS level's margin over the floor, which is what the detection
    thresholds are set from. A floor at SILENCE_DB means the input is digitally
    silent between sounds, so no floor is marked and the margin shows as '--'.
    The last column is '!' for CLIP_HOLD_SEC after a block reached full scale.
    '''
    shown = level if peak is None else peak
    silent_floor = noise_floor <= SILENCE_DB
    above = '{:>+5.1f}'.format(level - noise_floor) if not silent_floor else '   --'

    def column(db):
        span = METER_MAX_DB - METER_MIN_DB
        return max(0, min(METER_WIDTH, int(round((db - METER_MIN_DB) / span * METER_WIDTH))))

    filled = column(shown)
    floor = 0 if silent_floor else column(noise_floor)
    bar = ''.join(('#' if i >= floor else '-') if i < filled else '.' if i < floor else ' '
                  for i in range(METER_WIDTH))
    if clip_age is not None and clip_age < CLIP_HOLD_SEC:
        bar = bar[:-1] + '!'
    return '{}{} {:>6.0f}s {:>6.1f} dBFS {} |{}|{} {}{}'.format(
        C_DIM, SPINNER[tick % len(SPINNER)], elapsed, shown, above,
        bar, gate_state, partial[:40], C_OFF)


def add_listener_args(ap):
    '''Listening arguments shared by every program that opens a microphone.'''
    ap.add_argument('--list-devices', action='store_true', help='list input devices and exit')
    ap.add_argument('--device', type=int, default=None,
                    help='input device index (default: system default)')
    ap.add_argument('--model', default=None, help='path to a Vosk model directory')
    ap.add_argument('--rate', type=int, default=None, help='force a capture rate (default: negotiate)')
    ap.add_argument('--gate', type=float, nargs='?', const=-70.0, default=None,
                    help='absolute gate level in dBFS, overriding --gate-margin '
                         '(bare --gate uses -70)')
    ap.add_argument('--min-word-ms', type=float, default=MIN_WORD_MS,
                    help='reject matched words shorter than this (default %(default)s)')
    ap.add_argument('--gate-margin', type=float, default=GATE_MARGIN_DB,
                    help='gate audio below this many dB above the measured noise floor '
                         '(default %(default)s); --gate overrides with an absolute level')
    ap.add_argument('--no-gate', action='store_true',
                    help='feed all audio to the recognizer, however quiet')
    ap.add_argument('--endpoint-margin', type=float, default=ENDPOINT_MARGIN_DB,
                    help='most dB above the noise floor still counted as speech '
                         '(default %(default)s); the margin actually used is scaled '
                         'down to fit the measured speech-to-floor gap')
    ap.add_argument('--wav', default=None, help='replay a 16 kHz mono wav instead of the microphone')
    ap.add_argument('--say', default=None,
                    help='speak this phrase with the Windows TTS engine and feed the audio '
                         'in place of the microphone, exercising the full recognizer path')
    ap.add_argument('--say-level', type=float, default=SPEECH_LEVEL_DB,
                    help='level to scale the --say audio to, dBFS (default %(default)s, '
                         'which matches measured real speech on a laptop mic)')
    ap.add_argument('--say-repeat', type=int, default=1,
                    help='say the phrase this many times (default %(default)s)')
    ap.add_argument('--say-gap', type=float, default=3.0,
                    help='seconds of silence between repeats (default %(default)s)')
    ap.add_argument('--audio-port', type=int, default=None,
                    help='take audio from a local TCP connection on this port instead of the '
                         'microphone; used by test-programs/voice_sim.py')
    ap.add_argument('--seconds', type=float, default=None, help='stop automatically after N seconds')
    ap.add_argument('--quiet-partials', action='store_true', help='do not show the live status line')
    ap.add_argument('--debug-blocks', action='store_true',
                    help='log every audio block (level, partial, endpoint state) to the log file, '
                         'for diagnosing why a phrase was or was not detected')


def build_say_samples(args):
    '''Synthesize the --say phrase, repeated as asked, ready to feed to the listener.'''
    one = synth_speech(args.say, level_db=args.say_level)
    if args.say_repeat <= 1:
        return one
    gap = np.zeros(int(args.say_gap * SAMPLE_RATE), dtype=np.int16)
    pieces = []
    for i in range(args.say_repeat):
        if i:
            pieces.append(gap)
        pieces.append(one)
    return np.concatenate(pieces)
