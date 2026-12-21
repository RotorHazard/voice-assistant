#!/usr/bin/env python
'''Makes a running RotorHazard server speak a phrase, over SocketIO.

Sends the server's built-in 'play_callout_text' event, which runs the text
through RotorHazard's substitution engine and then broadcasts it as
'phonetic_text' to every connected client. A timer with an admin login refuses
the event without it, so the "username" and "password" in config.json are sent.

The sound itself is produced by the browser, not the server: the RotorHazard
web UI speaks 'phonetic_text' via articulate.js.

The browser can be on almost any page of the timer. The exceptions are the
stream overlay pages and the hardware log page, which are kept silent: there the
event arrives and is ignored. Note that the "Voice Test" button on the Settings
page calls the browser's speech directly and never involves SocketIO, so it does
not prove this path works.

This program confirms the server accepted and rebroadcast the text, which it
can check directly because the broadcast comes back to this client too.

Usage:
    python speak_test.py "pilot three you are clear to launch"
    python speak_test.py --message "race starting in ten seconds"
    python speak_test.py --interactive
    python speak_test.py --listen
'''

import argparse
import os
import sys
import time

# the shared modules live one directory up, alongside the assistant
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from rh_client import Client, DEFAULT_SERVER


def speak(client, text, timeout):
    '''Speak one phrase. True if it went out; says so when the login was refused.'''
    ok = client.speak(text, timeout)
    if not ok and client.rejected_for_auth():
        print(config.LOGIN_REFUSED)
    return ok


def interactive(client, args):
    '''Read phrases from stdin and speak each one.'''
    print('\nType a phrase and press Enter. Blank line or Ctrl+C to quit.')
    print('Prefix with "!" to send it as an on-screen message instead.\n')
    while True:
        try:
            line = input('speak> ').strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            return 0
        if line.startswith('!'):
            client.message(line[1:].strip(), args.interrupt, args.timeout)
        else:
            speak(client, line, args.timeout)


def main():
    ap = argparse.ArgumentParser(description='Make a RotorHazard server speak a phrase.')
    ap.add_argument('text', nargs='*', help='phrase to speak (omit for interactive mode)')
    ap.add_argument('--server', default=DEFAULT_SERVER,
                    help='RotorHazard base URL (default %(default)s)')
    ap.add_argument('--message', action='store_true',
                    help='send as an on-screen priority message instead of speech')
    ap.add_argument('--interrupt', action='store_true',
                    help='with --message, show it as an interrupting alert')
    ap.add_argument('--interactive', action='store_true', help='prompt for phrases repeatedly')
    ap.add_argument('--listen', action='store_true',
                    help='connect and print incoming events without sending anything')
    ap.add_argument('--timeout', type=float, default=5.0,
                    help='seconds to wait for the echo (default %(default)s)')
    ap.add_argument('--verbose', action='store_true', help='show all incoming events')
    args = ap.parse_args()

    creds, warnings = config.login(args.server)
    for warning in warnings:
        print('warning: {}'.format(warning))
    client = Client(args.server, args.verbose, auth=creds)
    try:
        client.connect()
    except Exception as ex:
        print('Could not connect to {}: {}'.format(args.server, ex))
        print('Is the RotorHazard server running?')
        return 2

    try:
        if args.listen:
            print('\nListening. Ctrl+C to stop.\n')
            while True:
                time.sleep(0.5)
        if args.interactive or not args.text:
            return interactive(client, args)
        text = ' '.join(args.text)
        ok = (client.message(text, args.interrupt, args.timeout) if args.message
              else speak(client, text, args.timeout))
        if ok:
            print('\nServer accepted and rebroadcast the text.')
            if not args.message:
                print('Heard nothing? A browser must be on a RotorHazard page with speech')
                print('enabled. Settings "Voice Test" does not count, it speaks locally')
                print('without involving the server.')
        return 0 if ok else 1
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        client.disconnect()


if __name__ == '__main__':
    sys.exit(main())
