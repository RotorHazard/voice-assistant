# Changing the commands

## Declaring commands

Phrasings live in commands.txt, one {section} per command:

    {version}
    what version [are you running]
    [what is your] software version
    report [your] version
    [say] version

Braces rather than brackets, because brackets already mean "optional" inside a
pattern -- a phrasing that happened to be entirely optional would otherwise read
as a section header.

Adding a phrasing needs no code change. Adding a new command also needs an entry
in HANDLERS in assistant.py, which maps the name to the code that runs; a
{section} with no handler, or a handler with no section, is reported as a
warning at startup rather than silently doing nothing.

Keep short filler words out of patterns where you can. Every word listed enters
the recognizer's vocabulary, and a short common word there gives silence
something to be mistaken for: an optional "the" in one phrasing was producing
twelve spurious matches per minute of silence. Because matching is a
subsequence, an unlisted word simply decodes as unknown and is skipped, so the
phrase still works when you say it.

That single declaration produces two things: the vocabulary the Vosk grammar is
built from, and the matcher. Deriving both from one source is not tidiness -- a
grammar restricts what can be recognized at all, so a phrasing known only to the
matcher can never be heard, and nothing reveals the mismatch until someone says
it out loud.

Pattern syntax:

    word            required, must appear in order
    [word ...]      optional, may be absent
    (this|that)     alternatives, one required
    <pilot>         slot, filled from a supplied value list

## Why matching is loose

A pattern matches as an ordered *subsequence*, not an exact sequence. Filler
words, a dropped word, or Vosk's [unk] between the words that matter will not
break a command. This is not theoretical: in testing, "what version are you
running" came back from the recognizer as "what version you running", and "what
is your software version" as "what your software version". Both still matched.

That looseness is only safe because the grammar has already restricted the
vocabulary to these words, so there is very little for a subsequence to match
against by accident.

## Ambiguity

Each candidate command is scored by how many words it matched. If the best two
come from different commands and are within one point, the utterance is refused
rather than guessed -- running the wrong command is worse than asking the
operator to repeat. Unmatched input answers with the fail tone alone, which says
everything that needs saying and says it immediately and locally; --reprompt
adds a spoken "say again" on top.

## Project files

    assistant.py                    the assistant
    commands.txt                    command phrasings, edited without touching code
    config.json                     settings for this machine (optional)
    config.example.json             template to copy to config.json
    config.py                       reads config.json
    voice_commands.py               pattern parsing, grammar and matching
    wake_listener.py                wake-phrase detection
    rh_client.py                    SocketIO client for the RotorHazard server
    console.py                      status line, logging, shared arguments
    tones.py                        local feedback tones
    get_model.py                    download a Vosk speech model
    models/                         Vosk models
    logs/                           assistant run logs
    doc/                            this documentation

    test-programs/wake_test.py      listen for the "Hey RotorHazard" wake phrase
    test-programs/speak_test.py     make a running RotorHazard server speak
    test-programs/listen_respond.py both together: wake word in, spoken reply out
    test-programs/voice_sim.py      drive the assistant from a menu, no microphone
    test-programs/callsign_test.py  can pilot callsigns be recognized by voice
    test-programs/callsign_test.json  the pilots it tests, editable
    test-programs/logs/             test-program run logs

The assistant and the test programs share wake_listener.py, console.py and
rh_client.py from the project root; the test programs add the parent directory
to sys.path to reach them.

---

[Back to the README](../README.md)
