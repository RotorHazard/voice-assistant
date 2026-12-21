#!/usr/bin/env python
'''Downloads and unpacks a Vosk English model into ./models.

Both models below support grammar-constrained recognition, which is what the
wake-word test relies on. The small model is the quick start; the lgraph model
is more accurate for the same feature set at a larger download.

Usage:
    python get_model.py small
    python get_model.py lgraph
    python get_model.py speaker      # for recognizing the operator's voice

A language model's end-of-speech settings are raised after unpacking, and on a
model already present, so running this again on another machine applies them
there too. The original file is kept as conf/model.conf.orig.
'''

import os
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(HERE, 'models')

MODELS = {
    'small': ('vosk-model-small-en-us-0.15', 40),
    'lgraph': ('vosk-model-en-us-0.22-lgraph', 128),
    # not a language model: the speaker model, which the assistant uses to tell
    # the operator's voice from anyone else's once a profile has been enrolled
    'speaker': ('vosk-model-spk-0.4', 13),
}
BASE_URL = 'https://alphacephei.com/vosk/models/{}.zip'

# Least trailing silence, in seconds, before Vosk itself ends an utterance. The
# models ship 0.5 s, which cut "what was the fastest speed today ... for david"
# at the pause and answered for the whole event. The assistant ends a command
# that nothing can extend after 0.5 s of quiet on its own, so raising these
# slows only phrases that could still grow.
ENDPOINT_MIN_SILENCE = {
    '--endpoint.rule2.min-trailing-silence': 1.0,
    '--endpoint.rule3.min-trailing-silence': 1.0,
}
LANGUAGE_MODELS = ('small', 'lgraph')


# reported in 5% steps so the output stays readable when redirected to a file
_last_step = [-1]


def progress(count, block_size, total_size):
    done = count * block_size
    if total_size <= 0:
        return
    step = int(min(100.0, done * 100.0 / total_size)) // 5
    if step == _last_step[0]:
        return
    _last_step[0] = step
    print('  {}% of {:.0f} MB'.format(step * 5, total_size / 1048576.0), flush=True)


def tune_endpoint(dest):
    '''Raise the end-of-speech settings in a model's conf/model.conf to at least
    ENDPOINT_MIN_SILENCE. Returns the settings changed.'''
    path = os.path.join(dest, 'conf', 'model.conf')
    if not os.path.isfile(path):
        print('No {}; end-of-speech settings left alone'.format(path))
        return []
    with open(path, encoding='utf-8') as fh:
        lines = fh.read().splitlines()
    changed = []
    for key, least in ENDPOINT_MIN_SILENCE.items():
        found = False
        for i, line in enumerate(lines):
            name, _, value = line.partition('=')
            if name.strip() != key:
                continue
            found = True
            try:
                current = float(value)
            except ValueError:
                current = 0.0
            if current < least:
                lines[i] = '{}={}'.format(key, least)
                changed.append('{} {} -> {}'.format(key, value.strip(), least))
        if not found:
            lines.append('{}={}'.format(key, least))
            changed.append('{} (absent) -> {}'.format(key, least))
    if changed:
        original = path + '.orig'
        if not os.path.exists(original):
            with open(path, encoding='utf-8') as src, open(original, 'w', encoding='utf-8') as out:
                out.write(src.read())
        with open(path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write('\n'.join(lines) + '\n')
    for change in changed:
        print('  set {}'.format(change))
    if not changed:
        print('End-of-speech settings already at least {}'.format(
            ', '.join('{}s'.format(v) for v in sorted(set(ENDPOINT_MIN_SILENCE.values())))))
    return changed


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else 'small'
    if which not in MODELS:
        sys.exit('Unknown model "{}". Choose one of: {}'.format(which, ', '.join(MODELS)))

    name, approx_mb = MODELS[which]
    url = BASE_URL.format(name)
    dest = os.path.join(MODELS_DIR, name)
    if os.path.isdir(dest):
        print('Already present: {}'.format(dest))
        if which in LANGUAGE_MODELS:
            tune_endpoint(dest)
        return 0

    os.makedirs(MODELS_DIR, exist_ok=True)
    zip_path = dest + '.zip'
    print('Downloading {} (~{} MB)'.format(url, approx_mb))
    urllib.request.urlretrieve(url, zip_path, reporthook=progress)
    print('\nUnpacking')
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(MODELS_DIR)
    os.remove(zip_path)
    if which in LANGUAGE_MODELS:
        tune_endpoint(dest)
    print('Ready: {}'.format(dest))
    return 0


if __name__ == '__main__':
    sys.exit(main())
