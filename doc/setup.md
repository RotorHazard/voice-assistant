# Setup and configuration

## Installing

Python 3.10 or later is needed.

    python -m pip install -r requirements.txt
    python get_model.py small        # or: python get_model.py lgraph

`get_model.py` also raises the model's end-of-speech silence from 0.5 s to
1.0 s (keeping the original as `conf/model.conf.orig`), so a pause before
"... for david" does not end the command early. Commands that cannot be
extended still end after 0.5 s, because the assistant ends those itself: after
0.5 s of quiet, or once the recognized words have stopped changing for 0.5 s,
which works in wind and chatter that keep the level up (logged `via=stable`). Run
it again on a machine whose model was downloaded before this, and it applies
the change to the model already there.

Vosk needs 16 kHz audio but many Windows devices refuse to open at that rate.
The capture rate is negotiated automatically: 16 kHz is used when the device
accepts it, otherwise the device's native rate is opened and resampled with
scipy. The startup banner reports which path was taken.

Both models are present in models/. The lgraph one is selected automatically;
pass --model models/vosk-model-small-en-us-0.15 to compare against the small one.

## Running

The assistant. Listens for "Hey RotorHazard" followed by a command in the same
breath, matches it, runs it, and has the server speak the answer.

    python assistant.py

It takes every listening option listed below -- --device,
--gate, --gate-margin, --no-gate, --min-word-ms, --endpoint-margin, --model, --rate, --wav, --say and the rest --
because the assistant and the test programs open the microphone through the same code. On top of
those it takes --server, --duck, --timeout, --reprompt, --reply-gap,
--follow-up, --commands, --config, --no-tones, --tone-volume, --tone-test and
--log. `python assistant.py --help` lists them all.

## Configuration

Anything that differs between one machine or timer and the next goes in
config.json, beside assistant.py, so a race-day setup is not a remembered
command line. The file is optional: without it the assistant behaves exactly as
it did before configuration existed. Copy config.example.json to config.json to
start.

    {
        "server": "192.168.0.99:5000",

        "username": "YourUsername",
        "password": "YourPassword",

        "race_management_enabled": false,
        "race_modification_enabled": false,

        "tone_volume": 0.25,
        "reply_gap": 0.15,
        "follow_up": 3.0,
        "timeout": 5.0,

        "device": null,
        "gate_margin": 6.0
    }

### Allowing changes to races

**By default the assistant is read-only:** it answers questions, but does not
start or stop races or change anyone's laps. Two settings in `config.json` allow
that, each on its own:

| Setting | What `true` allows |
| --- | --- |
| `race_management_enabled` | starting, stopping and saving races |
| `race_modification_enabled` | changing a pilot's laps: deleting and restoring the last lap, and recovering missed laps or re-marshaling with the timer's Auto Adjust |

Both are `false` unless set. To allow both, change them to:

    "race_management_enabled": true,
    "race_modification_enabled": true,

and restart the assistant. While a setting is off, its commands are still
recognized, but the answer is "race management is not enabled" or "race
modification is not enabled" and nothing is changed. The same can be done for
one run with `--race-management-enabled` and `--race-modification-enabled`.

See [Voice commands](commands.md) for the commands themselves, and which of them
ask for confirmation.

### How settings work

A key is a long option with its dashes turned into underscores, so --tone-volume
is "tone_volume" and --gate-margin is "gate_margin". Every option the
programs accept can be set this way, including all of the
[listening options](#listening-options).

Precedence is the usual one: a command-line argument beats config.json, which
beats the built-in default. That falls out of applying the file as the argument
parser's defaults, so --help always shows what is really in force.

The server address may be written without a scheme -- "192.168.0.99:5000" means
the same as "http://192.168.0.99:5000".

Credentials are the exception: "username" and "password" have no command-line
equivalent, deliberately. A password in a command line is readable by every
other process on the machine, while a file can at least be permissioned. They
are needed because RotorHazard guards play_callout_text with its admin
credentials; if the timer wants them and the file cannot supply them, the
assistant says so at startup and stops rather than failing silently on the first
command. A server with no admin password set needs neither key.

Mistakes are reported rather than ignored. An unknown key or a value of the
wrong type prints a warning and is skipped, so a typo cannot quietly do nothing.
A missing config.json is silent, since not having one is normal; a file named
explicitly with --config that does not exist is an error.

    --config PATH     read a different file (default: config.json beside
                      assistant.py, used only if present)

The version lives in the VERSION constant in assistant.py and is bumped with
every change. `--version` prints it; it also appears in the startup banner and
on the log's START line. It is deliberately not repeated here, because a number
written in two places is a number that disagrees with itself.

## Log files

Each run of the assistant writes a new log file, named for when it started:

    logs/assistant_<YYYYMMDD_HHMMSS>.log

The file's name is shown when the assistant starts and again when it stops. Use
`--log PATH` to put it somewhere else. The test programs write theirs to
`test-programs/logs/`.

The log holds the settings in use, everything that was heard, the commands that
were run and the answers given. The username and password in config.json are not
written to it. Old logs are not deleted automatically.

See [Reading the output](recognition.md#reading-the-output) for what the lines
mean.

## Running without a timer

    python assistant.py --sim

--sim runs the whole tool without a RotorHazard server. The wake word, the
matcher, the tones, the mic ducking and the timing all behave exactly as they
normally do; sends succeed and echo back what was sent, so nothing downstream
takes a different path. Replies are printed rather than spoken, and no browser
is needed. The one thing it cannot show is the server's own work: a %TOKEN% is
printed as itself, because expanding it is what the server would have done.

## Listening options

These apply to the assistant and to the test programs that listen.

    --device N          input device index (default: system default input)
    --model PATH        specific Vosk model directory
    --log PATH          log file path (default: logs/assistant_<timestamp>.log for the
                        assistant, test-programs/logs/ for the test programs)
    --rate N            force a capture rate (default: negotiate)
    --gate DBFS         absolute gate level, overriding --gate-margin. Keeps
                        ~300 ms of pre-roll so opening the gate cannot clip
                        the start of "Hey".
    --gate-margin DB    gate audio below this many dB above the measured noise
                        floor (default 6). Rides the floor, so one setting
                        suits a quiet room and an outdoor race.
    --no-gate           feed all audio to the recognizer, however quiet
    --min-word-ms N     reject matched words shorter than this (default 45)
    --endpoint-margin DB
                        most dB above the noise floor still counted as speech
                        (default 12). A ceiling, not a value: the margin used
                        is scaled down to fit the measured gap between the
                        floor and the loudest thing recently heard, so it
                        shrinks where there is no room for 12 dB.
    --seconds N         stop automatically after N seconds
    --quiet-partials    hide the live level/partial line
    --wav FILE          replay a 16 kHz mono wav instead of the microphone
    --say PHRASE        synthesize the phrase and feed it in place of the mic
    --say-level N       level to scale the injected audio to (default -20 dBFS)
    --say-repeat N      say the phrase N times (default 1)
    --say-gap N         seconds of silence between repeats (default 3)

## Feedback tones

The assistant plays four short tones itself, through the laptop's own speaker.
They are deliberately not produced by the server: an acknowledgement that
depends on a network round trip and on the browser having the right page open is
not an acknowledgement. They also arrive well before spoken confirmation, which
matters when the operator is flying and cannot look at anything.

    ready  523 -> 784 Hz, 250 ms  the heat is loaded and it is listening
    wake   880 Hz, 90 ms          you said only the wake phrase; go ahead
    ok     660 -> 990 Hz, 160 ms  a command was recognized and is running
    fail   500 -> 350 Hz, 200 ms  nothing matched; say it again

Success rises and failure falls, so the two are told apart by contour rather
than by remembering which pitch meant what. Ready has three notes where the
others have one or two, so a startup cannot be mistaken for an answer.

    --tone-test       play all four and exit, for setting the volume
    --tone-volume N   0 to 1 (default 0.25)
    --no-tones        silence them

Note what the wake tone does and does not mean. Detection fires at the *end* of
an utterance, so by the time the wake phrase is confirmed the command has
already been spoken too -- there is no moment at which "wake received" is known
but the outcome is not. Firing a wake tone and then an outcome tone back to back
would only be noise. So the wake tone is reserved for the case where the wake
phrase arrives *alone*, which is the one time it carries information: the
assistant is listening and waiting for a command.

Each tone is shaped with a 5 ms fade at both ends. An abrupt start or stop
clicks, and a click is a broadband transient of exactly the kind a speech
recognizer is most likely to fit to a word.

The microphone stays open while a tone plays, which was measured rather than
assumed. Fed through this recognizer, every tone at -20 to -40 dBFS produced no
word at all -- not even a fragment -- and a command spoken with a tone mixed
over its first 90 ms was still recognized correctly. A pure sine has no formant
structure for the acoustic model to fit a phone to. Muting instead would clip
the start of whatever is said next, which matters most for the wake tone, since
that one plays immediately before the operator speaks a command. Do not re-add
muting without re-running that measurement.

Playback is non-blocking, so a tone never delays recognition of what is said
next. If the output device is missing or busy, tones are disabled silently and
the rest of the assistant carries on.

---

[Back to the README](../README.md)
