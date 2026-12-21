#!/usr/bin/env python
'''Voice simulator: drive the assistant from a menu instead of a microphone.

Launches assistant.py, streams synthesized speech into it over a local socket,
and plays the same audio to your headphones so you hear what it heard. Nothing
goes through the microphone, so this works with headphones on, in a noisy room,
or while someone else is talking.

The audio takes the real path: it is synthesized speech fed through the same
recognizer, grammar, word filter and endpoint logic the microphone uses. Silence
is streamed continuously between phrases so the noise floor and endpointing
behave exactly as they do live -- this is not a shortcut that injects text.

Usage:
    python voice_sim.py
    python voice_sim.py --sim                    # no RotorHazard server needed
    python voice_sim.py --pilot monti            # include the per-pilot commands
    python voice_sim.py --server http://localhost:5000
    python voice_sim.py --output-device 5        # headphones

The menu takes single keystrokes; no Enter is needed except when typing your own
text. Use --line-mode if your terminal does not cooperate.
'''

import argparse
import os
import re
import queue
import subprocess
import sys
import threading
import time

import numpy as np
import sounddevice as sd

try:
    import msvcrt
except ImportError:
    msvcrt = None

# the shared modules live one directory up, alongside the assistant
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import socket

from wake_listener import BLOCK_MS, SAMPLE_RATE, SPEECH_LEVEL_DB, WAKE_PHRASE, synth_speech
import config
from voice_commands import Command, CommandSet, example_phrase, load_definitions
from assistant import CONFIRM_WORD, MODIFY_COMMANDS, RACE_COMMANDS, duck_seconds, strip_wake

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ASSISTANT = os.path.join(ROOT, 'assistant.py')
COMMANDS_FILE = os.path.join(ROOT, 'commands.txt')
CONFIG_FILE = os.path.join(ROOT, config.DEFAULT_NAME)
BLOCK_SAMPLES = int(BLOCK_MS * SAMPLE_RATE / 1000)
CR = chr(13)

# SAPI rate +2 is 1.28x normal speed, measured. +3 (1.45x) is closer to "50%
# faster" but at that speed the recognizer stops decoding the "hey" in the wake
# phrase entirely, downgrading every utterance to NAME_ONLY, which the assistant
# ignores. Do not raise this without re-checking that WAKE still fires.
#
# Note that faster speech also worsens an existing reliability problem: over a
# long-running session the forced final sometimes drops a word from a phrase the
# partial had decoded correctly. Measured over four repetitions of the longest
# phrase, rate 0 failed once and rate 2 failed twice. That is a fault in the
# recognizer path, not in this simulator, but it is more visible here.
DEFAULT_SPEECH_RATE = 2

# 25% quieter than the -20 dBFS the other programs synthesize at
DEFAULT_SAY_LEVEL = -22.5

# Extra delay before the next phrase may be sent. Zero by default, and that is
# safe: the feed streams queued phrases strictly in order, so a new phrase can
# never overlap an old one, and the only thing genuinely worth waiting out -- the
# assistant muting itself while it speaks a reply -- is handled separately. Once
# a phrase has been recognized, what is still streaming is only its trailing
# silence, and there is no reason to sit through that.
DEFAULT_GAP = 0.0

# the assistant's own line naming the heat it read, which is where the menu gets
# a pilot from when none was named on the command line
HEAT_RE = re.compile(r'heat \S+: (.+)$')
ANSI_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')

# waits shorter than this pass silently; announcing a half-second delay is worse
# than the delay
QUIET_WAIT_SEC = 0.9

# after a phrase that will produce a spoken reply, hold this long past the end of
# its audio so the reply has registered before the next phrase can be sent. A
# phrase that produces no reply -- the wake word alone, or something unknown --
# needs none of this, which is why it is applied selectively.
REPLY_OBSERVE_SEC = 3.0

# Fallback only. The assistant announces "mic ready" the moment its microphone
# is live again, and that is what normally ends the wait; this padding just
# covers the case where that line is missed, and is deliberately small so a
# countdown cannot outlive the reply by much.
REPLY_MARGIN_SEC = 1.0

# keys offered for menu entries, skipping the ones reserved below. '0' is last
# rather than after '9' so that adding it left every other entry on the key it
# already had.
MENU_KEYS = '123456789abdefghijklnoprstuvwxyz0,./;[]\\\'`!@#$%^&*('
RESERVED = {'=': 'enter your own text',
            '-': 'enter a command, with the wake phrase added for you',
            'm': 'show this menu again', 'q': 'quit'}
# 'c' answers a question the assistant has just asked, so it keeps the same key
# whatever else is in the menu, and is offered only when something can ask
CONFIRM_KEY = 'c'

# The two lap questions, spoken the way they are actually asked. Both are
# generated from commands.txt already, but as "laps david" and "lap david",
# which differ by one letter in the menu and by one letter in the audio -- the
# hardest possible pair to tell apart, and the pair whose answers differ most:
# a lap count from the server, a lap number worded by the assistant. Written out
# in full they are easy to pick and they exercise what the terse forms cannot,
# that the words around the ones that matter are skipped rather than in the way.
#
# Only phrasings, so there is still one source of truth for matching. Every word
# here beyond "lap", "laps" and the name is absent from the grammar and decodes
# as [unk], which is the point.
PILOT_PHRASES = [
    ('how many laps has {pilot} completed', 'lap count (expect "N laps")'),
    ('what lap is {pilot} on', 'lap number (expect "Lap N", or the fail tone)'),
]

# "repeat" as it is actually said. commands.txt lists only "repeat" and "again",
# so the generated entry is the bare word; these carry the unlisted "that" and
# "say", which must decode as [unk] and be skipped. Last in the menu, so adding
# them left every other entry on the key it already had.
REPEAT_PHRASES = [
    (WAKE_PHRASE + ' repeat that', 'repeat (expect the last answer again, or why not)'),
    (WAKE_PHRASE + ' say that again', 'repeat (expect the last answer again, or why not)'),
]

# phrases that exercise the paths no command definition covers
EXTRA_PHRASES = [
    (WAKE_PHRASE, 'wake word alone (expect the "listening" tone)'),
    (WAKE_PHRASE + ' what is the weather', 'unknown command (expect the "fail" tone)'),
    ('what version are you running', 'command with no wake word (expect nothing)'),
]


class AudioFeed():
    '''Streams continuous 16 kHz audio to the assistant, in real time.

    Silence is sent when idle rather than nothing at all: the assistant decides
    its endpoint from the audio level, so a stream that stopped between phrases
    would look like a stalled microphone rather than a quiet room.
    '''

    def __init__(self, port):
        self.port = port
        self.pending = queue.Queue()
        self.stop_flag = threading.Event()
        self.connected = threading.Event()
        self.sock = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _connect(self, timeout=20.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self.stop_flag.is_set():
            try:
                sock = socket.create_connection(('127.0.0.1', self.port), timeout=2.0)
                sock.settimeout(None)
                return sock
            except OSError:
                time.sleep(0.25)
        return None

    def _run(self):
        self.sock = self._connect()
        if self.sock is None:
            return
        self.connected.set()
        silence = np.zeros(BLOCK_SAMPLES, dtype=np.int16).tobytes()
        buf = np.zeros(0, dtype=np.int16)
        next_send = time.monotonic()
        while not self.stop_flag.is_set():
            while buf.size < BLOCK_SAMPLES:
                try:
                    buf = np.concatenate([buf, self.pending.get_nowait()])
                except queue.Empty:
                    break
            if buf.size >= BLOCK_SAMPLES:
                block, buf = buf[:BLOCK_SAMPLES].tobytes(), buf[BLOCK_SAMPLES:]
            elif buf.size:
                # pad the tail out to a full block and send it now. Holding a
                # partial block back instead would prepend it to the *next*
                # phrase, corrupting the first 157 ms -- exactly where the wake
                # word's "hey" lives, which made detection look unreliable.
                block = np.concatenate(
                    [buf, np.zeros(BLOCK_SAMPLES - buf.size, dtype=np.int16)]).tobytes()
                buf = np.zeros(0, dtype=np.int16)
            else:
                block = silence
            try:
                self.sock.sendall(block)
            except OSError:
                return
            next_send += BLOCK_MS / 1000.0
            time.sleep(max(0.0, next_send - time.monotonic()))

    def send(self, samples):
        self.pending.put(samples.astype(np.int16))

    def stop(self):
        self.stop_flag.set()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass


def build_menu(commands_file, pilot=None, race_management=False, race_modification=False):
    """One menu entry per command, plus the edge cases.

    One phrasing per command rather than all of them: there are more phrasings
    than there are keys to offer them under, and the surplus used to be dropped
    off the end of the list silently -- taking the three edge cases with it,
    which are the entries worth having. Use 'c' to type any other phrasing.

    The two lap questions are also offered in full, as PILOT_PHRASES explains.

    The race-management commands are hidden unless --race-management-enabled is
    passed, matching the assistant: without the flag it drops them from its
    grammar, so offering them here would only ever produce the fail tone.

    A command with a <pilot> slot needs a name the assistant will actually have
    in its grammar, which means one of the pilots in the current heat. The caller
    supplies one, from --pilot or from the heat the assistant read at startup;
    with neither -- no server, or an empty heat -- those commands are left out
    rather than offered with a name that cannot match.
    """
    entries = []
    try:
        definitions = load_definitions(commands_file)
    except (OSError, ValueError) as ex:
        print('warning: could not read {}: {}'.format(commands_file, ex))
        definitions = {}
    skipped = 0
    for name, patterns in definitions.items():
        if not patterns:
            continue
        if name in RACE_COMMANDS and not race_management:
            continue
        if name in MODIFY_COMMANDS and not race_modification:
            continue
        if any('<pilot>' in p for p in patterns) and not pilot:
            skipped += 1
            continue
        phrase = example_phrase(patterns[0], {'pilot': pilot or 'pilot', 'number': 'one', 'count': 'five'})
        entries.append(('{} {}'.format(WAKE_PHRASE, phrase), name))
    if pilot:
        entries.extend(('{} {}'.format(WAKE_PHRASE, text.format(pilot=pilot)), note)
                       for text, note in PILOT_PHRASES)
    entries.extend(EXTRA_PHRASES)
    entries.extend(REPEAT_PHRASES)
    if skipped:
        print('{} pilot commands hidden; they need a pilot, from --pilot or from the '
              'heat a connected timer has loaded'.format(skipped))
    return entries


def read_choice(prompt, line_mode):
    """Read one menu choice, as a single keystroke where the terminal allows it."""
    sys.stdout.write(prompt)
    sys.stdout.flush()
    if line_mode or msvcrt is None or not sys.stdin.isatty():
        try:
            return input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return "q"
    while True:
        ch = msvcrt.getch()
        code = ch[0] if ch else 0
        if code in (0, 224):        # arrow and function keys arrive as two bytes
            msvcrt.getch()
            continue
        if code in (3, 27):         # Ctrl+C, Esc
            print("q")
            return "q"
        if code in (10, 13):        # Enter alone selects nothing, but should still
            # behave like a terminal: getch does not echo, so without this the key
            # appears to do nothing at all
            sys.stdout.write(prompt)
            sys.stdout.flush()
            continue
        key = ch.decode("utf-8", "ignore").lower()
        if key:
            print(key)
            return key


def relay_output(proc, busy_until, heat_pilot=None):
    """Print the assistant's output as it arrives, so results appear inline.

    A "said:" line means the assistant is speaking a reply, and it mutes its own
    microphone for the length of that reply. Only then is there anything to wait
    for -- a wake word alone, or an unrecognized phrase, produces no reply and no
    mute, so the next phrase can follow immediately.

    The line naming the heat is watched as well, for the first callsign in it.
    Reading it from the assistant's own output rather than asking the server
    means the menu offers a pilot the assistant has definitely got, rather than
    one it might still be deriving.
    """
    for line in iter(proc.stdout.readline, ''):
        marker = line.find('said: ')
        if marker >= 0:
            busy_until[0] = (time.monotonic()
                             + duck_seconds(line[marker + 6:].strip()) + REPLY_MARGIN_SEC)
        elif 'mic ready' in line:
            # the assistant says exactly when it can hear again, so stop guessing
            busy_until[0] = 0.0
        elif heat_pilot is not None and heat_pilot[0] is None:
            found = HEAT_RE.search(ANSI_RE.sub('', line).strip())
            if found and found.group(1) != 'no pilots':
                heat_pilot[0] = found.group(1).split(',')[0].strip()
        sys.stdout.write('    | ' + line)
        sys.stdout.flush()


def wait_until_ready(ready_at, busy_until, line_mode):
    """Hold only as long as the assistant genuinely cannot hear.

    Two separate reasons to wait, and they are not the same thing. The previous
    phrase must finish streaming, always -- otherwise two phrases overlap. And
    if the assistant spoke a reply it muted its own microphone for the length of
    it, so anything sent during that window is discarded with its opening words
    missing, which looks exactly like a missed wake word.

    Only the first applies to a wake word alone or an unrecognized phrase: those
    produce no reply, so there is nothing to wait out. busy_until is set by the
    output relay when a reply actually happens, and is re-read on every pass so
    a reply arriving mid-wait extends it.
    """
    if max(ready_at, busy_until[0]) - time.monotonic() <= QUIET_WAIT_SEC:
        while time.monotonic() < max(ready_at, busy_until[0]):
            time.sleep(0.02)
        return True
    while True:
        now = time.monotonic()
        target = max(ready_at, busy_until[0])
        remaining = target - now
        if remaining <= 0:
            break
        what = "assistant still speaking" if busy_until[0] > ready_at else "phrase still playing"
        sys.stdout.write(CR + "  {}, {:4.1f}s (Esc to cancel) ".format(what, remaining))
        sys.stdout.flush()
        if msvcrt is not None and not line_mode and msvcrt.kbhit():
            ch = msvcrt.getch()
            if ch and ch[0] in (3, 27, ord("q")):
                sys.stdout.write(CR + "  cancelled" + " " * 46 + chr(10))
                return False
        time.sleep(0.1)
    sys.stdout.write(CR + " " * 56 + CR)
    sys.stdout.flush()
    return True


def main():
    ap = argparse.ArgumentParser(description='Drive the assistant from a menu, no microphone.')
    ap.add_argument('--server', default=None, help='RotorHazard base URL passed to the assistant')
    ap.add_argument('--port', type=int, default=8765, help='audio port (default %(default)s)')
    ap.add_argument('--output-device', type=int, default=None,
                    help='device to play the phrase to, e.g. headphones (default: system default)')
    ap.add_argument('--say-level', type=float, default=DEFAULT_SAY_LEVEL,
                    help='level to synthesize at, dBFS (default %(default)s)')
    ap.add_argument('--speech-rate', type=int, default=DEFAULT_SPEECH_RATE,
                    help='SAPI speech rate, -10 to 10 (default %(default)s = 1.28x; '
                         'above 2 the wake word stops being recognized)')
    ap.add_argument('--gap', type=float, default=DEFAULT_GAP,
                    help='extra seconds to wait before the next phrase may be sent '
                         '(default %(default)s). Not needed for correctness: phrases are '
                         'streamed in order, and a spoken reply is waited out separately.')
    ap.add_argument('--pilot', default=None,
                    help='a pilot to fill the <pilot> slot in the commands that name one '
                         '(default: the first pilot of the heat the assistant reads at '
                         'startup, if there is one)')
    ap.add_argument('--race-management-enabled', type=config.truth, nargs='?', const=True,
                    default=None, metavar='true|false',
                    help='offer the start, stop and save commands in the menu, and pass '
                         'the setting to the assistant. Read from the config file when '
                         'not given here')
    ap.add_argument('--race-modification-enabled', type=config.truth, nargs='?', const=True,
                    default=None, metavar='true|false',
                    help='offer the delete and restore lap commands in the menu, and pass '
                         'the setting to the assistant. Read from the config file when '
                         'not given here')
    ap.add_argument('--config', default=None,
                    help='JSON config file (default: {} beside the assistant, used only '
                         'if present)'.format(config.DEFAULT_NAME))
    ap.add_argument('--sim', action='store_true',
                    help='run the assistant without a RotorHazard server; nothing is '
                         'sent and replies are printed instead of spoken')
    ap.add_argument('--speaker', action='store_true',
                    help='let the assistant score the synthesized speech against the '
                         'enrolled voice profile. Off by default, since the speech engine '
                         'is not the operator and a threshold would refuse every phrase')
    ap.add_argument('--line-mode', action='store_true',
                    help='type a choice and press Enter instead of single keystrokes')
    ap.add_argument('--no-playback', action='store_true',
                    help='send to the assistant without playing it aloud')
    ap.add_argument('--list-devices', action='store_true', help='list output devices and exit')
    ap.add_argument('--commands', default=COMMANDS_FILE, help='command-definitions file')
    args, passthrough = ap.parse_known_args()

    if args.list_devices:
        print('Output devices:')
        for idx, dev in enumerate(sd.query_devices()):
            if dev['max_output_channels'] > 0:
                print('  {:>3}  {}'.format(idx, dev['name'][:60]))
        return 0

    # only the one setting is read here. The assistant reads the same file for
    # itself, so this is not about configuring the run -- it is about the menu
    # agreeing with the grammar the assistant will end up with
    config_path = args.config or CONFIG_FILE
    race_management = args.race_management_enabled
    if race_management is None:
        race_management, config_warnings = config.setting(
            config_path, 'race_management_enabled', config.truth, default=False)
        for warning in config_warnings:
            print('warning: {}'.format(warning))
        if race_management:
            print('race management enabled by {}'.format(config_path))
    race_modification = args.race_modification_enabled
    if race_modification is None:
        race_modification, config_warnings = config.setting(
            config_path, 'race_modification_enabled', config.truth, default=False)
        for warning in config_warnings:
            print('warning: {}'.format(warning))
        if race_modification:
            print('race modification enabled by {}'.format(config_path))

    # used only to guess whether a phrase will draw a spoken reply, and so
    # whether the next phrase has to wait for one
    try:
        definitions = load_definitions(args.commands)
    except (OSError, ValueError):
        definitions = {}
    known = CommandSet([Command(n, p) for n, p in definitions.items() if p])

    cmd = [sys.executable, '-u', ASSISTANT, '--audio-port', str(args.port), '--quiet-partials']
    # passed on deliberately rather than left to parse_known_args: declaring it
    # here takes it out of the passthrough, so it has to be put back
    if args.sim:
        cmd.append('--sim')
    # the phrases are synthesized, so they can never be the operator's voice;
    # scoring them is only useful when that is the thing being looked at
    if not args.speaker:
        cmd.append('--no-speaker')
    # passed on as a value rather than as a bare flag, so that turning it off on
    # this command line overrides a config file that turns it on -- otherwise the
    # menu and the assistant would disagree about which commands exist
    cmd += ['--race-management-enabled', 'true' if race_management else 'false']
    cmd += ['--race-modification-enabled', 'true' if race_modification else 'false']
    if args.config:
        cmd += ['--config', args.config]
    if args.server:
        cmd += ['--server', args.server]
    cmd += passthrough
    print('Launching: {}\n'.format(' '.join(cmd[1:])))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    busy_until = [0.0]
    heat_pilot = [None]
    relay = threading.Thread(target=relay_output, args=(proc, busy_until, heat_pilot),
                             daemon=True)
    relay.start()

    feed = AudioFeed(args.port)
    feed.start()
    # stops waiting as soon as the assistant exits, e.g. after --version or a startup error
    deadline = time.monotonic() + 25.0
    while not feed.connected.wait(0.5):
        if proc.poll() is not None:
            relay.join(2.0)
            if proc.returncode:
                print('\nThe assistant exited (code {}) before accepting an audio '
                      'connection.'.format(proc.returncode))
            return proc.returncode
        if time.monotonic() >= deadline:
            print('\nThe assistant never accepted an audio connection on port {}.'.format(args.port))
            proc.terminate()
            return 2
    # the recognizer needs a few blocks of quiet before its noise floor is
    # meaningful; sending the first phrase too early mangles it
    time.sleep(3.0)

    # Built here rather than before the launch, because without --pilot the name
    # comes from the heat the assistant has just read. By the time it accepts an
    # audio connection it has already printed that line: it reads the heat and
    # waits for the names before it opens the port, so nothing has to be waited
    # for here.
    #
    # The callsign is used as it is written, not as the assistant matches it. The
    # menu phrase is spoken rather than typed at the matcher, and the speech
    # engine and grammar that turn "Kwad" into "quad" for the assistant do the
    # same to it on the way in.
    pilot = args.pilot or heat_pilot[0]
    if pilot and not args.pilot:
        print('using {!r} from the current heat for the pilot commands'.format(pilot))
    menu = build_menu(args.commands, pilot, race_management, race_modification)
    if len(menu) > len(MENU_KEYS):
        print('warning: {} entries but only {} keys; the last {} are not '
              'reachable'.format(len(menu), len(MENU_KEYS), len(menu) - len(MENU_KEYS)))

    keyed = list(zip(MENU_KEYS, menu))

    # said on its own, with no wake phrase: it answers a question the assistant
    # has just asked rather than starting something new
    can_confirm = race_management or race_modification

    def show_menu():
        print('\n  Phrases (press a single key, no Enter):')
        for key, (phrase, note) in keyed:
            print('    {}) {:<52} {}'.format(key, phrase, note))
        if can_confirm:
            print('    {}) {:<52} {}'.format(CONFIRM_KEY, CONFIRM_WORD,
                                              'confirms a pending stop or delete'))
        for key, note in RESERVED.items():
            print('    {}) {}'.format(key, note))

    ready_at = [0.0]
    show_menu()
    try:
        while True:
            if proc.poll() is not None:
                print('\nThe assistant exited (code {}).'.format(proc.returncode))
                return 1
            choice = read_choice('\nsim> ', args.line_mode)
            if not choice:
                continue
            if choice in ('q', 'quit', 'exit'):
                break
            if choice in ('m', 'menu', '?'):
                show_menu()
                continue
            if choice == CONFIRM_KEY and can_confirm:
                phrase = CONFIRM_WORD
            elif choice in ('=', 'custom', '-'):
                # arbitrary text needs a whole line, so Enter does apply here
                try:
                    phrase = input('text> ').strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    continue
                if not phrase:
                    continue
                if choice == '-':
                    # the wake phrase is put in front so it does not have to be
                    # typed out on every try while working through phrasings
                    phrase = '{} {}'.format(WAKE_PHRASE, phrase)
            else:
                match = [entry for key, entry in keyed if key == choice]
                if not match:
                    print('  no such option')
                    continue
                phrase = match[0][0]

            samples = synth_speech(phrase, level_db=args.say_level, lead_sec=0.3,
                                   tail_sec=1.2, rate=args.speech_rate)
            if not wait_until_ready(ready_at[0], busy_until, args.line_mode):
                continue
            print('  speaking: {!r}'.format(phrase))
            feed.send(samples)
            if not args.no_playback:
                try:
                    sd.play(samples, SAMPLE_RATE, device=args.output_device, blocking=False)
                except Exception as ex:
                    print('  (could not play locally: {})'.format(ex))
            # the prompt returns straight away. Only a phrase that will draw a
            # reply charges the next send with a wait, because only then does the
            # assistant mute itself
            hold = args.gap
            if known.commands and known.match(strip_wake(phrase))[0] is not None:
                hold += samples.size / float(SAMPLE_RATE) + REPLY_OBSERVE_SEC
            ready_at[0] = time.monotonic() + hold
    finally:
        feed.stop()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        print('\nAssistant stopped.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
