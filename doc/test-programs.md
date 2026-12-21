# Test programs

## wake_test.py

Listening test for the "Hey RotorHazard" wake phrase, ahead of building the
voice control client. It uses a Vosk grammar-constrained recognizer, so no
model training is needed: "hey rotor hazard" is three ordinary English words
that are already in the Vosk lexicon.

### Running

    python test-programs/wake_test.py

The level bar on the status line reads dB above the measured noise floor rather
than absolute dBFS, so an empty bar means "no louder than the room" whatever the
room is, and the same speech looks the same on a machine that floors at -90 dBFS
and one that floors at -42.

Then say "Hey RotorHazard". The system default input device is used, which on
this laptop is the built-in Microphone Array. Only pass --device if you want a
different one:

    python test-programs/wake_test.py --list-devices
    python test-programs/wake_test.py --device 23

Its options are the [listening options](setup.md#listening-options).
See [Setup](setup.md) for installing, and
[How listening works](recognition.md) for reading what it prints.

### Injecting a spoken phrase

--say synthesizes the phrase with the Windows speech engine and feeds the
resulting audio in place of the microphone. It is not a shortcut that injects
text: the audio runs through the same recognizer, grammar, word filter and gate
as live microphone input, so what it exercises is the real path.

    python test-programs/wake_test.py --say "hey rotor hazard"
    python test-programs/wake_test.py --say "the rotor hazard timer is ready"
    python test-programs/listen_respond.py --say "hey rotor hazard" --say-repeat 2

To keep it faithful the audio is scaled to -20 dBFS, matching measured real
speech on this laptop's mic rather than the engine's near-full-scale output,
padded with 1 s of silence before and 1.5 s after so the recognizer sees the
usual quiet-speech-quiet pattern, and fed in realtime so latency and mic ducking
behave as they would live.

Both --wav and --say are available to wake_test.py and listen_respond.py.

### Unattended capture at a race

    python test-programs/wake_test.py --seconds 3600 --quiet-partials

Leave it running for a heat or a session with nobody deliberately saying the
phrase, then count the WAKE and NAME_ONLY lines in the log. That number is what
decides whether the grammar approach is good enough or whether a trained
openWakeWord model is needed.

## speak_test.py

Makes a running RotorHazard server speak a phrase, to prove out the control path
before any real voice commands are wired up.

    python test-programs/speak_test.py "pilot three you are clear to launch"
    python test-programs/speak_test.py --message "race starting in ten seconds"
    python test-programs/speak_test.py --interactive
    python test-programs/speak_test.py --listen

Options:

    --server URL     RotorHazard base URL (default http://localhost:5000)
    --message        send an on-screen priority message instead of speech
    --interrupt      with --message, show it as an interrupting alert
    --interactive    prompt for phrases repeatedly ("!" prefix sends a message)
    --listen         connect and print incoming events without sending
    --timeout N      seconds to wait for the echo (default 5)
    --verbose        show all incoming events, including the noisy periodic ones

### How it works

It sends RotorHazard's built-in 'play_callout_text' event with {'callout': text}.
The server runs that through its substitution engine and rebroadcasts it as
'phonetic_text' to every connected client. A timer with an admin login refuses
the event without it, so the `username` and `password` in config.json are sent.
Nothing else is read from that file: the timer's address comes from --server.

Because the result is a broadcast, it comes back to this client too, and that
echo is what the program waits for. Seeing the echo proves the server accepted
the text and pushed it out.

### Important

The server does not produce audio. RotorHazard's web UI speaks 'phonetic_text'
in the browser via articulate.js, and the echo confirms the server side only.

The browser can be on almost any page of the timer. The 'phonetic_text' handler
and the speech queue are in rotorhazard.js, which every page loads. The
exceptions are the stream overlay pages and the hardware log page, which are
kept silent: there the event arrives and is discarded.

The "Voice Test" button on the Settings page is not a valid check of this path.
It calls doSpeak() directly in the browser and never involves SocketIO, so it
confirms only that the browser's text-to-speech and voice volume are working.

Exit codes: 0 success, 1 sent but no echo within the timeout, 2 could not connect.

## listen_respond.py

Closes the loop: listens for "Hey RotorHazard" and has the RotorHazard server
speak a reply. Needs no changes to RotorHazard, since it uses the same
'play_callout_text' event that speak_test.py uses, with the same login from
config.json.

    python test-programs/listen_respond.py
    python test-programs/listen_respond.py --reply "go ahead"
    python test-programs/listen_respond.py --gate -85

It takes all of the [listening options](setup.md#listening-options), plus:

    --server URL          RotorHazard base URL (default http://localhost:5000)
    --reply TEXT          phrase for the server to speak (default "ready")
    --duck N              seconds to mute the mic after replying
                          (default: estimated from the reply length)
    --timeout N           seconds to wait for the server echo (default 5)
    --answer-name-only    also reply to "rotor hazard" without "hey"

The microphone is muted while the reply plays; see
[Mic ducking](recognition.md#mic-ducking).

### What it is for

Two things that only running it can answer: whether the acknowledgement comes
back fast enough to be useful, and whether hearing the timer answer through the
pilot-station speakers is workable while wearing goggles. The exit summary
reports min/median/max reply latency.

## voice_sim.py

Drives the assistant from a menu instead of a microphone. It launches
assistant.py itself, streams synthesized speech into it over a local socket, and
plays the same audio to your headphones so you hear what it heard.

    python test-programs/voice_sim.py
    python test-programs/voice_sim.py --sim                 # no server needed
    python test-programs/voice_sim.py --server http://localhost:5000
    python test-programs/voice_sim.py --output-device 5     # headphones

    --sim               run the assistant without a RotorHazard server
    --output-device N   where to play the phrase (--list-devices to find it)
    --no-playback       send to the assistant without playing it aloud
    --say-level N       level to synthesize at, dBFS (default -20)
    --port N            audio port (default 8765)
    --commands PATH     command-definitions file the menu is built from

--sim with --no-playback is the whole loop with no server, no browser and no
audio hardware in it at all: menu in, recognized command out, reply printed.

Any other arguments are passed straight through to assistant.py, so
--tone-volume, --gate and the rest still work.

### Why a socket rather than the speakers

Playing a phrase aloud and letting the microphone hear it does not work while
wearing headphones, and is unreliable in a noisy room. So the audio is delivered
directly: the assistant is launched with --audio-port and takes its input from a
local TCP connection instead of the microphone.

This is not a shortcut that injects text. The samples are real synthesized
speech and go through the same recognizer, grammar, word filter and endpoint
logic the microphone path uses. Silence is streamed continuously between
phrases, so the noise floor and endpointing behave as they do live -- a stream
that stopped between phrases would look like a stalled microphone rather than a
quiet room.

### Pacing, and a trap worth knowing about

    --gap N   seconds to wait after each phrase finishes streaming (default 10)

After running a command the assistant mutes its own microphone for as long as
the spoken reply takes -- it must, or it hears itself. A phrase sent during that
window is decoded but dropped unless it carries the whole wake phrase, so one
that starts just before the mic is live comes through; one sent earlier still
merges with the reply and may be lost. The result looks exactly like unreliable
wake-word detection.

It is not. Measured directly on the detection path, 20 repetitions of the
longest phrase gave 20/20 wake detections at both normal and +2 speech rate,
every one of which also matched its command. The recognizer is deterministic:
identical audio produces identical text, verified with both shared and freshly
created models.

So if phrases start being missed here, suspect the pacing before the wake word.
Raising --gap is the first thing to try.

### Speech settings

Phrases are synthesized at SAPI rate +2, measured at 1.28x normal speed, and at
-22.5 dBFS, 25% quieter than the -20 dBFS the other programs use. Both are
overridable with --speech-rate and --say-level.

Rate +2 is the ceiling, not a preference. Rate +3 is 1.45x and closer to "50%
faster", but at that speed the recognizer stops decoding the "hey" in the wake
phrase, so every utterance arrives as NAME_ONLY and the assistant ignores it.

### The menu

The menu takes single keystrokes -- no Enter, except when typing your own text
after "c". Keys are digits then letters, skipping c, m and q. Use --line-mode if
your terminal does not support raw keystrokes.

Built from commands.txt, one entry per phrasing, so it stays in step with the
commands as they are added. After those come three cases no command definition
covers: the wake word alone, an unknown command, and a command with no wake word
at all. "c" prompts for arbitrary text.

## callsign_test.py

Tests whether pilots can be addressed by voice.

    python test-programs/callsign_test.py
    python test-programs/callsign_test.py --interactive

Pilots come from callsign_test.json beside the program, exported from a
RotorHazard database. It is a plain file on purpose: trying a callsign the club
does not have yet is the point of a test, and that means adding one by hand
rather than inventing a pilot in a timer.

A callsign cannot simply be added to the recognizer's vocabulary. A Vosk grammar
accepts only words the model already knows and drops the rest silently, logging
"Ignoring word missing in vocabulary", so an unknown callsign raises no error and
simply never matches. What it can do is recognize in-lexicon words that sound
like the callsign, which is enough: the recognizer has to identify the pilot, not
spell them.

### Finding the words

Two derivations are tried, because each fails where the other works.

    normalizing     expands leetspeak, splits camelCase and run-together
                    words, strips repeated bookends. Good at decorated
                    spellings of real words -- D4V3 is "dave", xxRotorxx is
                    "rotor" -- and no use at all on a coinage.
    speak and hear  says the callsign with the same speech engine the test
                    programs synthesize with, then decodes it with a
                    recognizer that has no grammar. Good at coinages -- Kwad
                    comes back "quad", Nurk "newark" -- and wrong on decorated
                    spellings, which it reads out literally.

Both run and every distinct result is kept, so a name only has to survive one of
them. A form claimed by two pilots is reported rather than assigned: choosing
between two pilots by guess is worse than saying the name is ambiguous.

The rewrites escalate rather than all applying at once. Stripping repeated end
characters unconditionally turns Scott into "sco" and Matt into "ma", both real
words, so nothing downstream could tell that anything had gone wrong.

### The two modes

    --auto          (default) synthesize each name in a sentence and check the
                    right pilot comes back. Fast and repeatable, but it only
                    proves the scheme works against the voice that derived it.
    --testnames     work through the roster, asking for each name in turn
                    through the same WakeListener the assistant uses, and
                    report which pilot it was taken for. Slower than --auto,
                    and the one that counts.
    --interactive   listen for names in any order, reporting each, until
                    "exit" or "quit" is spoken. Nothing is prompted for and
                    nothing is scored -- for repeating the awkward ones and
                    watching what comes back.

    --pilots PATH   a different roster file
    --repeats N     tries per pilot with --testnames (default 2)
    --limit N       only the first N pilots
    --speech-rate N SAPI rate for synthesized speech (default 0)

Both listening modes ask for the name on its own rather than a whole sentence. The
wake word and the command words are tested elsewhere, and saying them twenty-one
times buries the one thing being measured. The grammar is still built from the
full sentence, so the recognizer chooses between the same words in both modes
and the two results stay comparable.

It takes the [listening options](setup.md#listening-options) too, so --device, --gate-margin and
the rest apply to the interactive mode.

### Hearing a name the way it will really be heard

Forms are derived from a name spoken on its own with nothing to confuse it, but
recognition happens with every other pilot in the grammar, and having them there
changes what comes back. "Steven G" derives as "steven g" -- yet once Geovani's
phonetic "Geeavani" puts "gee" into the grammar, the decoder prefers it and
returns "steven gee", a form nobody owned, so the name resolved to the other
Steven.

So a third pass runs once the grammar exists: each name is decoded again through
that grammar, and whatever it answers is kept as another form, unless another
pilot already owns it. The vocabulary cannot grow doing this, because whatever
comes back is made of words the grammar already contained.

### Recognizing and identifying are separate

Every derived form goes into the grammar, including forms two pilots share. An
earlier version left shared ones out, which made those names unrecognizable
rather than merely ambiguous: "randy" decodes at full confidence when the
grammar contains it and as [unk] when it does not, and the program reported that
as a recognition failure when nothing was wrong with the recognition at all.

Leaving them in is also safer. With "steven" absent, a synthesized "Steven"
decoded as "david" -- the nearest word the grammar did contain -- so asking for
one pilot would have answered about another, silently. With it present the worst
case is a name known to be shared.

Against the 21-pilot roster all 21 are recognized. Four are reported as shared:
two pilots called Steven, and Randy alongside a Randy2 whose phonetic is set to
"Randy". Which pilot such a name means has to be settled somewhere other than the
recognizer -- by the heat they are flying in, or by giving one of them a
distinguishing phonetic.

---

[Back to the README](../README.md)
