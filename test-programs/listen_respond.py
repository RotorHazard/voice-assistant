#!/usr/bin/env python
'''Closes the loop: listens for "Hey RotorHazard" and has the server speak a reply.

This is the first end-to-end voice test. It needs no changes to RotorHazard --
it uses the 'play_callout_text' event, the same one speak_test.py uses, with the
login from config.json -- and it exists to answer two questions that only running it can settle:
how quickly the acknowledgement comes back, and whether hearing the timer answer
through the pilot-station speakers is workable while wearing goggles.

The microphone is muted while the reply is being spoken. Without that the
assistant hears its own reply through the speakers and can retrigger on it,
which matters here because RotorHazard speaks through the same speakers the
operator is listening to.

A browser must be on a RotorHazard page for the reply to be audible.

Usage:
    python listen_respond.py
    python listen_respond.py --reply "go ahead"
    python listen_respond.py --server http://localhost:5000 --gate -85
    python listen_respond.py --say "hey rotor hazard"
'''

import argparse
import os
import sys
import time
from datetime import datetime

# the shared modules live one directory up, alongside the assistant
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from wake_listener import TAG_NAME_ONLY, TAG_WAKE, WakeListener, find_model, list_devices
from console import (ERASE, IS_TTY, LEVEL_REPORT_SEC, C_DIM, C_OFF, C_WAKE, Logger,
                     add_listener_args, build_say_samples, meter_line)
from rh_client import Client, DEFAULT_SERVER
from wake_test import LOGS_DIR, MODELS_DIR

DEFAULT_REPLY = 'ready'

# rough speaking rate used to guess how long the reply will take, so the mic can
# stay muted until it has finished; --duck overrides it
SECONDS_PER_WORD = 0.45
DUCK_MARGIN_SEC = 1.0


def duck_seconds(text):
    return len(text.split()) * SECONDS_PER_WORD + DUCK_MARGIN_SEC


def main():
    ap = argparse.ArgumentParser(
        description='Listen for the wake word and have RotorHazard speak a reply.')
    add_listener_args(ap)
    ap.add_argument('--server', default=DEFAULT_SERVER,
                    help='RotorHazard base URL (default %(default)s)')
    ap.add_argument('--reply', default=DEFAULT_REPLY,
                    help='phrase for the server to speak (default %(default)r)')
    ap.add_argument('--duck', type=float, default=None,
                    help='seconds to mute the mic after replying (default: estimated from --reply)')
    ap.add_argument('--timeout', type=float, default=5.0,
                    help='seconds to wait for the server echo (default %(default)s)')
    ap.add_argument('--answer-name-only', action='store_true',
                    help='also reply to "rotor hazard" without "hey" (off by default)')
    ap.add_argument('--log', default=None, help='log file path (default: logs/respond_<timestamp>.log)')
    args = ap.parse_args()

    if args.list_devices:
        list_devices()
        return 0

    model_path = find_model(args.model, MODELS_DIR)
    say_samples = build_say_samples(args) if args.say else None
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = args.log or os.path.join(
        LOGS_DIR, 'respond_{}.log'.format(datetime.now().strftime('%Y%m%d_%H%M%S')))
    log = Logger(log_path)
    duck = args.duck if args.duck is not None else duck_seconds(args.reply)

    creds, warnings = config.login(args.server)
    for warning in warnings:
        print('warning: {}'.format(warning))
    client = Client(args.server, verbose=False, auth=creds)
    try:
        client.connect()
    except Exception as ex:
        print('Could not connect to {}: {}'.format(args.server, ex))
        print('Is the RotorHazard server running?')
        log.write('ERROR', 'connect failed: {}'.format(ex), echo=False)
        log.close()
        return 2

    print('Loading model: {}'.format(os.path.basename(model_path)))
    started = time.monotonic()
    stats = {'wake': 0, 'answered': 0, 'no_echo': 0}
    latencies = []

    level_window = []
    last_level_report = [started]

    def on_tick(level, partial, gate_state, tick):
        level_window.append(level)
        if args.debug_blocks:
            log.write('BLOCK', 'n={:<5} lvl={:>6.1f} floor={:>6.1f} endpt={:>6.1f} quiet={:<3} '
                      'pend={:<3} gate={} partial={!r}'.format(
                          tick, level, listener.noise_floor, listener.endpoint_threshold,
                          listener.quiet_blocks, listener.pending_blocks, gate_state, partial),
                      echo=False)
        if not args.quiet_partials and IS_TTY:
            sys.stdout.write(ERASE + meter_line(
                level, partial, time.monotonic() - started, tick, gate_state,
                listener.noise_floor, listener.clip_age(), listener.peak_db))
            sys.stdout.flush()
        # logged so a run that detects nothing still leaves evidence of why
        now = time.monotonic()
        if now - last_level_report[0] >= LEVEL_REPORT_SEC and level_window:
            log.write('LEVEL', 'avg={:.1f} peak={:.1f} min={:.1f} noise_floor={:.1f} '
                      'endpoint_at={:.1f} dBFS over {}s'.format(
                          sum(level_window) / len(level_window), max(level_window),
                          min(level_window), listener.noise_floor,
                          listener.endpoint_threshold, LEVEL_REPORT_SEC), echo=False)
            level_window.clear()
            last_level_report[0] = now

    def on_reject(via, why):
        log.write('REJECT', 'via={:<7} {}'.format(via, why), echo=False)

    listener = WakeListener(
        model_path, device=args.device, rate=args.rate, gate=None if args.no_gate else args.gate,
        min_word_ms=args.min_word_ms,
        gate_margin_db=None if args.no_gate else args.gate_margin,
        endpoint_margin_db=args.endpoint_margin,
        on_reject=on_reject, on_tick=on_tick,
        on_audio_status=lambda s: log.write('AUDIO', 'stream status: {}'.format(s)))

    log.write('START', "server='{}' reply='{}' duck={:.1f}s device='{}' gate={}".format(
        args.server, args.reply, duck, listener.device_name, args.gate), echo=False)
    print('Device: {}'.format(listener.device_name))
    print('Server: {}'.format(args.server))
    print('Reply:  {!r}  (mic muted {:.1f}s while it plays)'.format(args.reply, duck))
    print('Log:    {}'.format(log_path))
    if say_samples is not None:
        print('Injecting: {!r} x{} at {:.0f} dBFS\n'.format(
            args.say, args.say_repeat, args.say_level))
    else:
        print('Say "Hey RotorHazard". Ctrl+C to stop.\n')

    answer_tags = (TAG_WAKE, TAG_NAME_ONLY) if args.answer_name_only else (TAG_WAKE,)

    try:
        for found in listener.listen(seconds=args.seconds, wav=args.wav,
                                     samples=say_samples, realtime=say_samples is not None):
            log.write(found.tag, "via={:<7} text='{}'".format(found.via, found.text))
            if found.tag not in answer_tags:
                continue
            # heard while the reply played: only the full wake phrase counts
            if found.result.get('muted') and found.tag != TAG_WAKE:
                continue
            stats['wake'] += 1
            # muted before sending so audio buffered during the round trip is
            # discarded too, not just the audio while the reply is speaking
            listener.mute(duck)
            sent = time.monotonic()
            ok = client.speak(args.reply, args.timeout)
            listener.mute(duck)
            if ok:
                elapsed = (time.monotonic() - sent) * 1000.0
                latencies.append(elapsed)
                stats['answered'] += 1
                log.write('REPLY', "{:.0f}ms  text='{}'".format(elapsed, args.reply))
                print(ERASE + C_WAKE + 'replied in {:.0f} ms'.format(elapsed) + C_OFF)
            elif client.rejected_for_auth():
                stats['no_echo'] += 1
                log.write('REPLY', 'refused: authentication required', echo=False)
                print(ERASE + config.LOGIN_REFUSED)
            else:
                stats['no_echo'] += 1
                log.write('REPLY', 'no echo within {:.1f}s'.format(args.timeout))
                print(ERASE + C_DIM + 'sent, but no echo from server' + C_OFF)
    except KeyboardInterrupt:
        pass
    except Exception as ex:
        log.write('ERROR', str(ex), echo=False)
        raise
    finally:
        runtime = time.monotonic() - started
        summary = 'runtime={:.1f}s wake={} answered={} no_echo={}'.format(
            runtime, stats['wake'], stats['answered'], stats['no_echo'])
        log.write('STOP', summary, echo=False)
        print(ERASE)
        print(summary)
        if latencies:
            print('reply latency ms: min={:.0f} median={:.0f} max={:.0f}'.format(
                min(latencies), sorted(latencies)[len(latencies) // 2], max(latencies)))
        print('Log written to {}'.format(log_path))
        client.disconnect()
        log.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
