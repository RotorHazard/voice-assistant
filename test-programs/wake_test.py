#!/usr/bin/env python
'''Wake-word listening test for the RotorHazard voice assistant.

Listens for "hey rotor hazard", prints every recognition to the console and
appends it to a log file so false accepts can be counted afterwards. The
detection itself lives in wake_listener.py; this is the console front end.

Recognitions are tagged WAKE (the full phrase), NAME_ONLY ("rotor hazard"
without "hey", which is what people say at races), FRAGMENT (a stray single
word from noise) and OTHER. Only WAKE counts as a false accept.

Uses the system default input device unless --device says otherwise.

Usage:
    python wake_test.py
    python wake_test.py --list-devices
    python wake_test.py --seconds 3600 --quiet-partials
    python wake_test.py --gate -70
'''

import argparse
import os
import sys
import time
from datetime import datetime

import numpy as np

# the shared modules live one directory up, alongside the assistant
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wake_listener import (TAG_FRAGMENT, TAG_NAME_ONLY, TAG_OTHER, TAG_WAKE,
                           WakeListener, find_model, format_words, list_devices, min_conf)
from wake_listener import SAMPLE_RATE
from console import (ERASE, IS_TTY, LEVEL_REPORT_SEC, C_OFF, C_WAKE, Logger,
                     add_listener_args, build_say_samples, meter_line)

# models are shared from the project root; logs sit alongside the test programs
HERE = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(os.path.dirname(HERE), 'models')
LOGS_DIR = os.path.join(HERE, 'logs')


def main():
    ap = argparse.ArgumentParser(description='Wake-word listening test ("hey rotor hazard").')
    add_listener_args(ap)
    ap.add_argument('--log', default=None, help='log file path (default: logs/wake_<timestamp>.log)')
    args = ap.parse_args()

    if args.list_devices:
        list_devices()
        return 0

    model_path = find_model(args.model, MODELS_DIR)
    say_samples = build_say_samples(args) if args.say else None
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = args.log or os.path.join(
        LOGS_DIR, 'wake_{}.log'.format(datetime.now().strftime('%Y%m%d_%H%M%S')))
    log = Logger(log_path)

    print('Loading model: {}'.format(os.path.basename(model_path)))

    counts = {TAG_WAKE: 0, TAG_NAME_ONLY: 0, TAG_FRAGMENT: 0, TAG_OTHER: 0}
    started = time.monotonic()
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
        now = time.monotonic()
        if now - last_level_report[0] >= LEVEL_REPORT_SEC and level_window:
            log.write('LEVEL', 'avg={:.1f} peak={:.1f} min={:.1f} noise_floor={:.1f} '
                      'endpoint_at={:.1f} dBFS over {}s'.format(
                          float(np.mean(level_window)), float(np.max(level_window)),
                          float(np.min(level_window)), listener.noise_floor,
                          listener.endpoint_threshold, LEVEL_REPORT_SEC), echo=False)
            del level_window[:]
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

    log.write('START', "model='{}' device='{}' capture_rate={} gate={} grammar={}".format(
        os.path.basename(model_path), listener.device_name, listener.capture_rate,
        args.gate, listener.grammar), echo=False)
    print('Device: {}'.format(listener.device_name))
    print('Rate:   {} Hz{}'.format(
        listener.capture_rate, ' (resampled to 16000)' if listener.resampler else ''))
    print('Gate:   {}'.format('{:.0f} dBFS'.format(args.gate) if args.gate is not None else 'off'))
    print('Log:    {}'.format(log_path))
    if say_samples is not None:
        print('Injecting: {!r} x{} at {:.0f} dBFS ({:.1f}s of audio)\n'.format(
            args.say, args.say_repeat, args.say_level, say_samples.size / float(SAMPLE_RATE)))
    elif args.wav:
        print('Replaying: {}\n'.format(args.wav))
    else:
        print("Say \"Hey RotorHazard\". Ctrl+C to stop.\n")

    try:
        for found in listener.listen(seconds=args.seconds, wav=args.wav,
                                     samples=say_samples, realtime=say_samples is not None):
            counts[found.tag] += 1
            detail = "via={:<7} text='{}'".format(found.via, found.text)
            # confidence is omitted for fragments; under a grammar it is near-meaningless
            if found.tag != TAG_FRAGMENT:
                conf = min_conf(found.result)
                if conf is not None:
                    detail = 'conf={:.2f}  {}'.format(conf, detail)
                detail += format_words(found.result)
            log.write(found.tag, detail)
    except KeyboardInterrupt:
        pass
    except Exception as ex:
        log.write('ERROR', str(ex))
        raise
    finally:
        runtime = time.monotonic() - started
        summary = 'runtime={:.1f}s wake={} name_only={} fragment={} other={}'.format(
            runtime, counts[TAG_WAKE], counts[TAG_NAME_ONLY],
            counts[TAG_FRAGMENT], counts[TAG_OTHER])
        log.write('STOP', summary, echo=False)
        print(ERASE)
        print(summary)
        if runtime > 60:
            per_hour = 3600.0 / runtime
            print('wake     {:.1f}/hour  <- false accepts, if nobody said the phrase'.format(
                counts[TAG_WAKE] * per_hour))
            print('fragment {:.1f}/hour  <- noise reaching the decoder, not a false accept'.format(
                counts[TAG_FRAGMENT] * per_hour))
        print('Log written to {}'.format(log_path))
        log.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
