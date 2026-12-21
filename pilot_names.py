#!/usr/bin/env python
'''Working out how a pilot's callsign can be recognized.

A callsign cannot simply be added to the recognizer's vocabulary: a Vosk grammar
accepts only words the model already knows, and it drops the rest silently --
"Ignoring word missing in vocabulary" -- so an unknown callsign raises no error
and never matches. What it can do is recognize in-lexicon words that sound like
the callsign, which is enough, because the recognizer only has to identify the
pilot rather than spell them.

Three passes, because each finds what the others miss:

  normalizing     expands leetspeak, splits camelCase and run-together words,
                  and strips repeated bookends. Good at decorated spellings of
                  real words -- D4V3 is "dave", xxRotorxx is "rotor" -- and no
                  use at all on a coinage.

  speak and hear  says the callsign with the same speech engine the test
                  programs synthesize with, then decodes it with a recognizer
                  that has no grammar and so may answer with any word it knows.
                  Good at coinages -- Kwad comes back "quad", Nurk "newark" --
                  and wrong on decorated spellings, which it reads out literally.

  refine          hears each name once more through the finished grammar. Forms
                  are derived from a name spoken with nothing to confuse it, but
                  recognition happens with every other pilot present, and that
                  changes the answer: "Steven G" derives as "steven g", yet once
                  another pilot's "gee avani" puts "gee" in the grammar the
                  decoder returns "steven gee" instead.

Every distinct result is kept, so a name only has to survive one of them. A form
two pilots share is reported rather than assigned -- picking one of two pilots by
guess is worse than saying the name is ambiguous -- but it stays in the grammar,
because leaving it out would make the name unrecognizable rather than merely
ambiguous.

Shared by assistant.py, which derives the pilots of the current heat, and by
test-programs/callsign_test.py, which measures how well it works.
'''

import json
import os
import re

import numpy as np

from wake_listener import SAMPLE_RATE, synth_many

# digits that stand in for letters in a callsign
LEET = str.maketrans({'4': 'a', '3': 'e', '0': 'o', '1': 'i', '5': 's', '7': 't', '8': 'b'})


def load_lexicon(model_path):
    '''Every word the model can produce, read from its graph.'''
    words_file = os.path.join(model_path, 'graph', 'words.txt')
    if not os.path.exists(words_file):
        raise OSError('no words.txt under {}; cannot check the lexicon'.format(model_path))
    lexicon = set()
    with open(words_file, encoding='utf-8', errors='replace') as fh:
        for line in fh:
            parts = line.split()
            if parts:
                lexicon.add(parts[0].lower())
    return lexicon


def spoken_form(callsign, name='', phonetic=''):
    '''The name to work from, by the server's own rule in Pilot.spoken_callsign.

    Phonetic first, then callsign, then name, so the name recognized here is the
    name RotorHazard already speaks.
    '''
    return (phonetic or '').strip() or (callsign or '').strip() or (name or '').strip()


def segment(token, lexicon):
    '''Split a run-together token into known words, longest first, or None.'''
    if not token:
        return []
    for size in range(len(token), 1, -1):
        if token[:size] in lexicon:
            rest = segment(token[size:], lexicon)
            if rest is not None:
                return [token[:size]] + rest
    return None


def split_words(text):
    '''Break a callsign at case changes and digit boundaries, and expand leetspeak.'''
    spaced = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', text)
    spaced = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', spaced)
    spaced = re.sub(r'(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])', ' ', spaced)
    spaced = spaced.translate(LEET).lower()
    return re.sub(r'[^a-z ]+', ' ', spaced).split()


def strip_bookends(tokens):
    '''Drop a repeated run of one character from each end, as in xxRotorxx.'''
    return [re.sub(r'^(.)\1+|(.)\2+$', '', t) or t for t in tokens]


def normalize(text, lexicon):
    '''Rewrite a callsign as known words, or None if it cannot be.

    Rewrites are tried gently first and only escalate when the gentler one leaves
    a word the model does not know. Applying them all at once mangles ordinary
    names: stripping repeated end characters turns Scott into "sco" and Matt into
    "ma", which are real words, so nothing downstream can tell anything is wrong.

    There is deliberately no spelling-out fallback. Turning "Kwad" into
    "k w a d" would satisfy the lexicon and guarantee a miss, because the
    operator says the word rather than its letters; leaving it unresolved hands
    it to the speak and hear pass, which gets it right.
    '''
    plain = split_words(text)
    for tokens in (plain, strip_bookends(plain)):
        out = []
        for token in tokens:
            if token in lexicon:
                out.append(token)
            else:
                pieces = segment(token, lexicon)
                if pieces is None:
                    out = None
                    break
                out.extend(pieces)
        if out:
            return ' '.join(out)
    return None


def decode(rec, audio):
    '''Decode one clip with a recognizer that is reused between clips.

    Reset rather than rebuild: constructing a recognizer is the expensive part,
    especially the grammar-free one, and doing it per name costs more than the
    decoding does.
    '''
    rec.Reset()
    rec.AcceptWaveform(audio.astype(np.int16).tobytes())
    return json.loads(rec.FinalResult()).get('text', '').strip()


def derive(pilots, model, lexicon, rate=0, progress=None):
    '''Work out how each pilot can be said, and where the ways collide.

    Every name is synthesized in one run of the speech engine and decoded by one
    reused recognizer, because doing either per name means paying for a whole
    speech-engine process and a recognizer build every time.

    Each pilot gains a 'forms' list. Returns the claims map from form to the
    pilot ids that answer to it, and the synthesized clips, which the refine pass
    needs so it does not have to speak everything again.
    '''
    import vosk
    for pilot in pilots:
        pilot.setdefault('spoken', spoken_form(pilot.get('callsign'), pilot.get('name'),
                                               pilot.get('phonetic')))
    clips = synth_many([p['spoken'] for p in pilots], level_db=-20.0,
                       lead_sec=0.3, tail_sec=0.6, rate=rate)
    rec = vosk.KaldiRecognizer(model, SAMPLE_RATE)
    claims = {}
    for index, (pilot, clip) in enumerate(zip(pilots, clips), 1):
        if progress:
            progress(index, len(pilots), pilot['spoken'])
        heard = ' '.join(w for w in decode(rec, clip).split() if w in lexicon) \
            if clip is not None else None
        forms = []
        for form in (normalize(pilot['spoken'], lexicon), heard):
            if form and form not in forms:
                forms.append(form)
        pilot['forms'] = forms
        for form in forms:
            claims.setdefault(form, []).append(pilot['id'])
    return claims, clips


def refine(pilots, claims, clips, model, vocab, wake_phrase, on_add=None):
    '''Add what the finished grammar actually hears for each name.

    A form another pilot already answers to is not taken, since that would move
    the confusion rather than remove it.

    The vocabulary cannot grow here: whatever comes back is made of words the
    grammar already contained, so only the slot values change and the recognizer
    itself does not have to be rebuilt.
    '''
    import vosk
    grammar = json.dumps([wake_phrase] + sorted(vocab) + ['[unk]'])
    rec = vosk.KaldiRecognizer(model, SAMPLE_RATE, grammar)
    added = []
    for pilot, clip in zip(pilots, clips):
        if clip is None:
            continue
        form = ' '.join(w for w in decode(rec, clip).split() if w != '[unk]')
        if not form or form in pilot['forms']:
            continue
        owners = claims.get(form, [])
        if any(owner != pilot['id'] for owner in owners):
            continue
        pilot['forms'].append(form)
        if pilot['id'] not in owners:
            claims.setdefault(form, []).append(pilot['id'])
        added.append((pilot, form))
        if on_add:
            on_add(pilot, form)
    return added


def owners_of(claims):
    '''Map each form to the pilot ids answering to it, for resolving a slot.'''
    return dict(claims)
