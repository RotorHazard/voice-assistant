#!/usr/bin/env python
'''Test whether pilot callsigns can be recognized by voice.

A callsign cannot simply be added to the recognizer's vocabulary: a Vosk grammar
accepts only words the model already knows, and it drops the rest silently --
"Ignoring word missing in vocabulary" -- so an unknown callsign raises no error
and never matches. What it can do is recognize in-lexicon words that sound like
the callsign, which is enough, because the recognizer only has to identify the
pilot rather than spell them.

Two ways of finding those words are used together, because each fails where the
other works:

  normalizing     expands leetspeak, splits camelCase and run-together words,
                  and strips repeated bookends. Good at decorated spellings of
                  real words -- D4V3 is "dave", xxRotorxx is "rotor" -- and no
                  use at all on a coinage.

  speak and hear  says the callsign with the same speech engine the test
                  programs synthesize with, then decodes it with a recognizer
                  that has no grammar and so may answer with any word it knows.
                  Good at coinages -- Kwad comes back "quad", Nurk "newark" --
                  and wrong on decorated spellings, which it reads out literally.

Both are tried and every distinct in-lexicon result is kept as a way of saying
that pilot, so a name only has to survive one of them.

A third pass runs once the grammar exists. Forms are derived from a name spoken
on its own, but recognition happens with every other pilot present, and having
them there changes what comes back: "Steven G" derives as "steven g", yet once
Geovani's "gee avani" puts "gee" in the grammar the decoder returns "steven gee"
instead. Each name is heard again through the finished grammar and whatever it
answers is kept too, unless another pilot already owns it.

Two modes:

    --auto          synthesize each name and check it is recognized. Fast and
                    repeatable, but it only proves the scheme works against the
                    same voice that derived it.
    --testnames     work through the roster, asking for each name in turn and
                    reporting which pilot it was taken for. Slower than --auto,
                    and the one that counts: a real voice, a real room and the
                    real listening path. Only the name is asked for, not a whole
                    sentence -- the wake word and the command words are tested
                    elsewhere, and reciting them here buries what is measured.
    --interactive   listen for names in any order, reporting each, until "exit"
                    or "quit" is spoken. Nothing is prompted for and nothing is
                    scored; this is for repeating the awkward ones and watching
                    what comes back.

Pilots come from callsign_test.json beside this program, so a callsign the club
does not have yet can be tried by adding one to the file.

Usage:
    python callsign_test.py
    python callsign_test.py --testnames
    python callsign_test.py --interactive
    python callsign_test.py --pilots other-roster.json
'''

import argparse
import json
import os
import re
import sys
from datetime import datetime

import numpy as np

# the shared modules live one directory up, alongside the assistant
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wake_listener import (SAMPLE_RATE, WAKE_PHRASE, WakeListener, find_model, list_devices,
                           synth_many)
from console import IS_TTY, Logger, add_listener_args
from pilot_names import decode, derive, load_lexicon, refine
from voice_commands import Command, CommandSet

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MODELS_DIR = os.path.join(ROOT, 'models')
LOGS_DIR = os.path.join(HERE, 'logs')

# The command shape the slot is exercised in. Its wording does not matter to the
# test; what matters is that a name has to be picked out of a sentence rather
# than heard on its own, which is how it will really arrive.
PILOT_PATTERN = 'fastest lap <pilot>'
PILOT_COMMAND = 'fastest_lap'

# Interactive runs ask for the name alone. The grammar is still built from the
# sentence above so both modes offer the recognizer the same words to choose
# between, and their results stay comparable; only what has to be matched
# differs.
NAME_PATTERN = '<pilot>'

# spoken rather than typed, so a listening session can be ended without reaching
# for the keyboard
EXIT_WORDS = ('exit', 'quit')

DEFAULT_PILOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'callsign_test.json')

def load_pilots(path):
    '''Read pilots from the JSON roster beside this program.

    A file rather than the RotorHazard database, because a file can be edited:
    trying a callsign the club does not have yet is the point of a test, and
    that means adding one by hand rather than inventing a pilot in a timer.

    The spoken form follows the server's own rule in Database.Pilot's
    spoken_callsign -- phonetic if set, then callsign, then name -- so the name
    tested is the name RotorHazard already speaks.
    '''
    with open(path, encoding='utf-8') as fh:
        doc = json.load(fh)
    entries = doc.get('pilots') if isinstance(doc, dict) else doc
    if not isinstance(entries, list):
        raise ValueError('{}: expected a list of pilots'.format(path))
    pilots = []
    for entry in entries:
        callsign = (entry.get('callsign') or '').strip()
        name = (entry.get('name') or '').strip()
        phonetic = (entry.get('phonetic') or '').strip()
        spoken = phonetic or callsign or name
        if not spoken:
            continue
        pilots.append({'id': entry.get('id'), 'callsign': callsign,
                       'phonetic': phonetic, 'spoken': spoken})
    return pilots


def build_matcher(claims, pattern=PILOT_PATTERN):
    '''A CommandSet with one slot-bearing command, and a form to pilots lookup.

    Every derived form goes into the grammar, including forms two pilots share.
    Leaving a shared one out makes the name unrecognizable rather than merely
    ambiguous: "randy" decodes at full confidence when the grammar contains it,
    and as [unk] when it does not. Recognizing a word and identifying a pilot are
    separate steps, and only the second is allowed to come out undecided.
    '''
    commands = CommandSet([Command(PILOT_COMMAND, [pattern])])
    commands.set_slot('pilot', sorted(claims))
    return commands, dict(claims)


def resolve(commands, owner, text):
    '''Which pilots a decoded phrase could mean, and the form it was heard as.'''
    rest = re.sub(r'\b' + re.escape(WAKE_PHRASE) + r'\b', ' ', text).strip()
    command, slots = commands.match(rest)
    if not command:
        return [], slots
    form = slots.get('pilot')
    if not form:
        return [], 'no pilot in the phrase'
    return owner.get(form, []), form


def spoken_phrase(name):
    '''The whole sentence a name has to survive being part of.'''
    return '{} fastest lap {}'.format(WAKE_PHRASE, name)


def report_derivation(pilots, claims, log):
    '''Print what each pilot can be recognized as, and collect the hopeless.'''
    print()
    print('  {:<3} {:<14} {:<12} {}'.format('id', 'callsign', 'phonetic', 'recognized as'))
    unusable = []
    for pilot in pilots:
        forms = pilot['forms']
        shared = [f for f in forms if len(claims[f]) > 1]
        if not forms:
            note = 'NOTHING - cannot be recognized'
            unusable.append(pilot)
        elif len(shared) == len(forms):
            note = 'heard, but shared with another pilot: ' + ' / '.join(forms)
        else:
            note = ' / '.join('{}{}'.format(f, ' (shared)' if f in shared else '')
                              for f in forms)
        print('  {:<3} {:<14} {:<12} {}'.format(
            pilot['id'], pilot['callsign'][:14], pilot['phonetic'][:12], note))
        log.write('DERIVE', 'id={} callsign={!r} phonetic={!r} forms={}'.format(
            pilot['id'], pilot['callsign'], pilot['phonetic'], forms), echo=False)
    return unusable


def run_auto(pilots, commands, owner, model, vocab, rate, log):
    '''Synthesize each name in a sentence and see which pilot comes back.'''
    import vosk
    grammar = json.dumps([WAKE_PHRASE] + sorted(vocab) + ['[unk]'])
    testable = [p for p in pilots if p['forms']]
    clips = synth_many([spoken_phrase(p['spoken']) for p in testable], level_db=-20.0,
                       lead_sec=0.3, tail_sec=0.8, rate=rate)
    rec = vosk.KaldiRecognizer(model, SAMPLE_RATE, grammar)
    hits, misses, shared = 0, [], []
    print()
    print('  Automated: each name synthesized and fed to the grammar recognizer.')
    print()
    for pilot, audio in zip(testable, clips):
        if audio is None:
            misses.append(pilot)
            print('  {:<14} {:<7} would not synthesize'.format(pilot['spoken'][:14], 'MISS'))
            continue
        heard = decode(rec, audio)
        ids, form = resolve(commands, owner, heard)
        heard_it = pilot['id'] in ids
        hits += heard_it
        if not heard_it:
            misses.append(pilot)
        elif len(ids) > 1:
            shared.append(pilot)
        print('  {:<14} {:<7} heard {!r}'.format(
            pilot['spoken'][:14],
            'ok' if heard_it and len(ids) == 1 else 'shared' if heard_it else 'MISS', heard))
        log.write('AUTO', 'id={} spoken={!r} heard={!r} form={!r} ids={}'.format(
            pilot['id'], pilot['spoken'], heard, form, ids), echo=False)
    return hits, misses, shared


def describe(pilots_by_id, ids):
    '''Name the pilots an utterance could have meant.'''
    if not ids:
        return 'no match'
    named = ['{} (id {})'.format(pilots_by_id[i]['callsign'] or pilots_by_id[i]['spoken'], i)
             for i in ids if i in pilots_by_id]
    if len(named) == 1:
        return named[0]
    return 'shared by ' + ', '.join(named)


def run_listening(pilots, commands, owner, listener, log):
    '''Listen for pilot names until told to stop, reporting each one.

    Nothing is prompted for and nothing is scored: this is for saying names in
    any order, repeating the awkward ones, and watching what comes back. Stopping
    is spoken rather than typed, because the point is to keep hands and eyes off
    the machine -- which is the whole reason the assistant exists.
    '''
    pilots_by_id = {p['id']: p for p in pilots}
    print()
    print('  Listening. Say a pilot name, or "exit" to stop.')
    print()
    for found in listener.listen():
        words = found.text.split()
        if any(word in EXIT_WORDS for word in words):
            print('  heard {!r}, stopping'.format(found.text))
            log.write('LISTEN', 'stop word heard: {!r}'.format(found.text), echo=False)
            return
        ids, form = resolve(commands, owner, found.text)
        print('  heard {:<28} -> {}'.format(repr(found.text), describe(pilots_by_id, ids)))
        log.write('LISTEN', 'heard={!r} form={!r} ids={}'.format(
            found.text, form, ids), echo=False)


def run_testnames(pilots, commands, owner, listener, log, repeats):
    '''Ask for each name on its own, and say which pilot it was taken for.

    Only the name is asked for, not a whole sentence. Reciting "hey rotorhazard
    fastest lap ..." twenty-one times tests the wake word and the command words,
    both already covered elsewhere, and buries the one thing being measured here.

    A pilot is asked for again after a miss rather than moved past, because one
    miss says nothing: what is worth knowing is how many names need a second
    try, and that cannot be seen if every name is asked once.
    '''
    pilots_by_id = {p['id']: p for p in pilots}
    print()
    print('  Interactive: say just the pilot name when prompted. Ctrl+C to stop.')
    hits, asked, misses, shared = 0, 0, [], []
    stream = listener.listen()
    for pilot in pilots:
        if not pilot['forms']:
            continue
        for _ in range(repeats):
            print()
            print('  Say:  {}'.format(pilot['spoken']))
            sys.stdout.write('        listening ... ')
            sys.stdout.flush()
            found = next(stream, None)
            if found is None:
                return hits, asked, misses, shared
            ids, form = resolve(commands, owner, found.text)
            heard_it = pilot['id'] in ids
            asked += 1
            hits += heard_it
            print('heard {!r}'.format(found.text))
            print('        -> {}{}'.format(
                describe(pilots_by_id, ids),
                '' if heard_it else '   WRONG, wanted {}'.format(
                    describe(pilots_by_id, [pilot['id']]))))
            log.write('SPOKEN', 'id={} spoken={!r} heard={!r} form={!r} ids={}'.format(
                pilot['id'], pilot['spoken'], found.text, form, ids), echo=False)
            if heard_it:
                if len(ids) > 1:
                    shared.append(pilot)
                break
            misses.append((pilot, found.text))
    return hits, asked, misses, shared


def main():
    ap = argparse.ArgumentParser(description='Test recognition of pilot callsigns.')
    add_listener_args(ap)
    ap.add_argument('--pilots', default=DEFAULT_PILOTS,
                    help='JSON roster to read pilots from (default: %(default)s)')
    ap.add_argument('--testnames', action='store_true',
                    help='work through the roster, asking for each name in turn')
    ap.add_argument('--interactive', action='store_true',
                    help='listen for pilot names until "exit" or "quit" is spoken')
    ap.add_argument('--repeats', type=int, default=2,
                    help='tries allowed per pilot with --testnames (default %(default)s)')
    ap.add_argument('--limit', type=int, default=None, help='only the first N pilots')
    ap.add_argument('--speech-rate', type=int, default=0,
                    help='SAPI rate for synthesized speech, -10 to 10 (default %(default)s)')
    ap.add_argument('--log', default=None, help='log file path')
    args = ap.parse_args()

    if args.list_devices:
        list_devices()
        return 0
    model_path = find_model(args.model, MODELS_DIR)
    try:
        lexicon = load_lexicon(model_path)
        pilots = load_pilots(args.pilots)
    except (OSError, ValueError) as ex:
        print('Could not start: {}'.format(ex))
        return 2
    if args.limit:
        pilots = pilots[:args.limit]
    if not pilots:
        print('No pilots in {}'.format(args.pilots))
        return 2

    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = args.log or os.path.join(
        LOGS_DIR, 'callsign_{}.log'.format(datetime.now().strftime('%Y%m%d_%H%M%S')))
    log = Logger(log_path)

    print('Model:   {} ({} words)'.format(os.path.basename(model_path), len(lexicon)))
    print('Pilots:  {} from {}'.format(len(pilots), os.path.basename(args.pilots)))
    log.write('START', 'pilots_file={!r} pilots={} model={!r} lexicon={}'.format(
        args.pilots, len(pilots), os.path.basename(model_path), len(lexicon)), echo=False)

    import vosk
    vosk.SetLogLevel(-1)
    model = vosk.Model(model_path)

    def progress(index, total, name):
        # redrawn in place on a terminal, one line per pilot when redirected, so
        # a captured run does not come out as a single unreadable line
        sys.stdout.write('  deriving {}/{}  {:<24}{}'.format(
            index, total, name[:24], '\r' if IS_TTY else '\n'))
        sys.stdout.flush()

    claims, clips = derive(pilots, model, lexicon, args.speech_rate, progress)
    if IS_TTY:
        sys.stdout.write('\r' + ' ' * 46 + '\r')

    listening = args.testnames or args.interactive
    pattern = NAME_PATTERN if listening else PILOT_PATTERN
    commands, owner = build_matcher(claims, pattern)
    # the exit words join the grammar so they can be heard at all, and the
    # command words stay in it so the recognizer is choosing between the same
    # options in every mode and the results stay comparable
    vocab = commands.vocabulary(
        PILOT_PATTERN.replace('<pilot>', '').split() + list(EXIT_WORDS))

    # a second pass, now that the grammar the names will compete in exists
    def note_refined(pilot, form):
        log.write('REFINE', 'id={} spoken={!r} also heard as {!r}'.format(
            pilot['id'], pilot['spoken'], form), echo=False)

    if refine(pilots, claims, clips, model, vocab, WAKE_PHRASE, note_refined):
        commands, owner = build_matcher(claims, pattern)
    unusable = report_derivation(pilots, claims, log)

    def open_microphone():
        return WakeListener(
            model_path, device=args.device, rate=args.rate,
            gate=None if args.no_gate else args.gate,
            min_word_ms=args.min_word_ms,
            gate_margin_db=None if args.no_gate else args.gate_margin,
            endpoint_margin_db=args.endpoint_margin, extra_vocab=vocab)

    try:
        if args.interactive:
            listener = open_microphone()
            print()
            print('Device:  {}'.format(listener.device_name))
            run_listening(pilots, commands, owner, listener, log)
            log.write('STOP', 'listening ended', echo=False)
            log.close()
            print('  log written to {}'.format(log_path))
            return 0
        if args.testnames:
            listener = open_microphone()
            print()
            print('Device:  {}'.format(listener.device_name))
            hits, total, misses, shared = run_testnames(
                pilots, commands, owner, listener, log, max(1, args.repeats))
            missed = ['{} (heard {!r})'.format(p['spoken'], t) for p, t in misses]
        else:
            hits, misses, shared = run_auto(pilots, commands, owner, model, vocab,
                                            args.speech_rate, log)
            total = len([p for p in pilots if p['forms']])
            missed = [p['spoken'] for p in misses]
    except KeyboardInterrupt:
        print()
        log.write('STOP', 'interrupted', echo=False)
        log.close()
        return 0

    print()
    print('  recognized {} of {}'.format(hits, total))
    if missed:
        print('  missed: {}'.format(', '.join(missed)))
    if shared:
        print('  heard but shared with another pilot: {}'.format(
            ', '.join('{} (id {})'.format(p['callsign'], p['id']) for p in shared)))
        print('  the name is recognized; which pilot it means has to be settled')
        print('  elsewhere -- by the heat they are in, or a distinguishing phonetic.')
    if unusable:
        print('  no usable form: {}'.format(
            ', '.join('{} (id {})'.format(p['callsign'], p['id']) for p in unusable)))
    log.write('STOP', 'hits={} of {} unusable={}'.format(
        hits, total, [p['id'] for p in unusable]), echo=False)
    log.close()
    print('  log written to {}'.format(log_path))
    return 0


if __name__ == '__main__':
    sys.exit(main())
