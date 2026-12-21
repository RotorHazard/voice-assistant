#!/usr/bin/env python
'''JSON configuration for the voice assistant.

One file holds what differs between one timer and the next -- the server address
and its admin credentials above all -- so a race-day setup is not a remembered
command line. Every key is optional and a missing file is not an error, so the
programs behave exactly as they did before configuration existed.

Precedence is the usual one: a command-line argument beats the config file,
which beats the built-in default. That falls out of applying the file as
argparse defaults rather than merging it afterwards, so there is no per-option
precedence code to get wrong, and --help keeps showing what is really in force.

Keys are argparse destinations, so --tone-volume is written "tone_volume". The
two exceptions are "username" and "password", which have no command-line
equivalent on purpose: a password in argv is readable by every other process on
the machine, while a file can at least be permissioned.
'''

import json
import os
from urllib.parse import urlsplit

DEFAULT_NAME = 'config.json'

# credentials are config-only, deliberately; see the module docstring
AUTH_KEYS = ('username', 'password')


def truth(value):
    """Read a true/false setting, from the command line or from the file.

    Given as an argparse type rather than using store_true, so that the file is
    checked as strictly as the command line. load() only converts a value whose
    option declares a type, so a store_true flag takes whatever the file holds:
    "race_management_enabled": "false" is a non-empty string, and the setting
    it was meant to turn off would be turned on instead. That is tolerable for
    a flag that controls output. It is not tolerable for one that decides
    whether a voice can stop a race.
    """
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('true', 'yes', 'on', '1'):
        return True
    if text in ('false', 'no', 'off', '0'):
        return False
    raise ValueError('{!r} is not true or false'.format(value))


def setting(path, key, convert=None, default=None):
    """One value from the config file, for a program that reads only a few.

    Returns (value, warnings). load() applies a whole file to a parser and
    reports every key that parser does not know, which is right for the
    assistant -- it knows them all -- and wrong for a test program that knows
    three: the other settings are not mistakes there, and reporting them as such
    would train people to ignore the warnings that matter.

    A file that will not parse is reported rather than raised. The caller wants
    one optional setting out of it, and failing to read that is not a reason to
    refuse to start.
    """
    warnings = []
    if not os.path.exists(path):
        return default, warnings
    try:
        with open(path, encoding='utf-8') as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as ex:
        return default, ['{}: {}'.format(path, ex)]
    if not isinstance(raw, dict) or key not in raw:
        return default, warnings
    value = raw[key]
    if convert is None:
        return value, warnings
    try:
        return convert(value), warnings
    except (TypeError, ValueError):
        return default, ['{}: {!r} is not valid for {!r}, ignored'.format(path, value, key)]


def dest_types(ap):
    '''Map each argparse destination to its declared type, where it has one.

    Reaches into ap._actions because argparse exposes no public equivalent. It is
    read-only and the attribute has been stable across every 3.x release.
    '''
    return {a.dest: a.type for a in ap._actions if a.type is not None}


def known_dests(ap):
    '''Every destination the parser will accept, for rejecting typos in the file.'''
    return {a.dest for a in ap._actions}


def load(path, ap, explicit=False):
    '''Read a config file into (settings, auth, warnings).

    settings is ready for ap.set_defaults(). A file that is absent is silently
    empty unless it was named explicitly, because the default path is a
    convenience and its absence is the normal case; a path the user typed is a
    statement of intent and a missing one is an error worth reporting.
    '''
    warnings = []
    if not os.path.exists(path):
        if explicit:
            raise OSError('config file not found: {}'.format(path))
        return {}, {}, warnings
    with open(path, encoding='utf-8') as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError('{}: top level must be a JSON object'.format(path))

    dests, types = known_dests(ap), dest_types(ap)
    settings, auth = {}, {}
    for key, value in raw.items():
        if key in AUTH_KEYS:
            auth[key] = value
        elif key not in dests:
            warnings.append('{}: unknown setting {!r}, ignored'.format(path, key))
        elif value is None:
            settings[key] = None
        elif key in types and not isinstance(value, bool):
            # JSON carries real numbers and booleans, so this only ever fires on
            # a genuine mistake such as "timeout": "five"
            try:
                settings[key] = types[key](value)
            except (TypeError, ValueError):
                warnings.append('{}: {!r} is not valid for {!r}, ignored'.format(
                    path, value, key))
        else:
            settings[key] = value
    return settings, auth, warnings


def credentials(auth, url):
    '''(username, password), or None when the server needs no authentication.

    Falls back to userinfo in the server URL, which resolve_ipv4() preserves, so
    "http://admin:secret@timer:5000" works without a config file at all.
    '''
    user = auth.get('username') or ''
    password = auth.get('password') or ''
    if not user:
        parts = urlsplit(url)
        if parts.username:
            user, password = parts.username, parts.password or ''
    return (user, password) if user else None


# what a program says when the timer refuses to speak for it
LOGIN_REFUSED = ('The timer refused: it requires admin credentials. Check the "username" '
                 'and "password" values in config.json.')


def login(url, path=None):
    """The login for a program that takes nothing else from the config file.

    Returns (credentials, warnings), credentials being as credentials() gives
    them. The file is config.json beside this module unless path names another.
    """
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), DEFAULT_NAME)
    auth, warnings = {}, []
    for key in AUTH_KEYS:
        auth[key], problems = setting(path, key)
        warnings.extend(p for p in problems if p not in warnings)
    return credentials(auth, url), warnings
