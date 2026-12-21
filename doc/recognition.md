# How listening works

## Reading the output

Each recognition is tagged:

    WAKE        the full phrase "hey rotor hazard"
    NAME_ONLY   "rotor hazard" without "hey"
    FRAGMENT    a stray single word (just "hazard", just "rotor")
    OTHER       anything else matching the grammar
    MUTED       heard while the mic was muted for a reply, and dropped

The assistant's log has more tags, for what it did with what it heard:

    NAME_VOICED  "rotor hazard" without "hey", taken as a wake because the
                 voice is the operator's (see operator-voice.md)
    WAKE_OTHER   a wake refused because the voice is not the operator's
    SPEAKER      the voice profile in use, or a wake whose voice was not judged
    LISTEN       the wake phrase or the name alone: listening for the command
    HOLD         the start of a command, held for the rest
    RETRY        a command said again without the wake phrase, after the fail tone
    MISSED       a command that ended on "for" with the pilot's name not heard
    NOMATCH      no command matched, with the reason
    COMMAND      the command that matched, and its pilot or number
    NOTHING      a command with nothing to answer, such as no race data
    ACTION       a race or lap command: sent, done, or refused by the timer
    CONFIRM      a confirmation asked for, given, ignored, not given in time,
                 or skipped because it is a practice run
    MARSHAL      an Auto Adjust request and the timer's answer
    REPEAT       the question asked again by "repeat"
    SPEAK        a reply sent to the timer to be spoken, as sent and as spoken
    EMPTY        a reply the timer left blank, and what was said instead
    TOKEN        a %TOKEN% the timer could not fill in
    READY        the microphone live again after a reply
    QUEUE        the timer's speech queue held or let go
    PILOTS       the pilots of the current heat, when it changes
    CALLOUTS     how many numbered callouts the Run page has
    START        the assistant's version, server, microphone and commands
    CONFIG       the config file and every setting in use
    SERVER       the timer's version and the minimum required
    RESOLVE      the timer's address as looked up
    GREET        the greeting spoken at startup
    LINK         the connection to the timer lost or back
    ENROLL       a voice profile being recorded (--enroll)
    AUDIO        a problem reported by the microphone
    WARN         something that may stop the assistant working fully
    ERROR        something that failed
    STOP         the totals for the run, as it ends
    BLOCK        each 250 ms of audio, only with --debug-blocks

Each recognition line also says how the utterance ended. `via=` is what ended it: `final`
is Vosk's own end of speech, `gate` the level gate closing, `forced` the
assistant after a quiet spell, and `stable` the assistant once the recognized
words stopped changing. `tail=` is the seconds from the last word to that end,
and `unk=` how many words were heard as unknown and dropped. A command cut off
by an early `final` shows a tail of about the end-of-speech silence (1.0 s with
the model as `get_model.py` leaves it, 0.5 s without); a word that was heard
but not recognized shows as `unk=1` instead.

While a reply is being spoken the mic is muted, but the audio is still decoded.
An utterance with any of it in is acted on only if it has the full wake phrase,
and is marked `over reply` in the log; anything else is logged as `MUTED`,
with the tag it would have had, and dropped. So a "hey rotor hazard" said over
the end of a reply is heard whole, instead of losing its first words to the mute
and arriving as a command with no wake. During a stop confirmation everything
heard while muted is dropped, wake phrase or not: the answer has to come once
the mic is live.

A Vosk grammar restricts the vocabulary but still allows any sequence of the
allowed words, and its [unk] token is poorly calibrated, so noise can get fitted
to a real word rather than rejected. Those are FRAGMENT and are NOT false
accepts; only WAKE counts as one.

To stop noise being force-fitted, each matched word is dropped if it is too
short:

    --min-word-ms N     minimum duration of a matched word (default 45)

Words are filtered individually and the surviving text is re-classified, so a
genuine phrase still reports when all of its words hold up, while a phrase with
one bogus word degrades to FRAGMENT instead of falsely reporting a WAKE. Dropped
words are recorded in the log as REJECT lines (file only, not console) so the
thresholds can be tuned against real data.

There used to be a loudness test as well. It was removed in 1.32.0: logged for a
field session, it would have dropped words from 10 genuine commands -- "stop"
from "stop race", a pilot's name -- and from no false trigger, because its
threshold rode the loudest recent sound, which outdoors is the timer's own
speech or a gust.

These defaults come from measurement on this laptop's mic, not guesswork: real
speech ran 180-480 ms per word at -18 to -23 dBFS, while 75 s of captured room
ambience matched no words at all. There is a very wide margin between the two.

Wakes detected from a partial result have no per-word timings available (Vosk's
SetPartialWords empties partials when a grammar is active), so those are checked
against the loudest 200 ms in the buffered utterance instead.

Each line carries a via= field. via=forced is the normal case: the phrase was
finalized because the audio level dropped, which is how the endpoint is decided
here. via=final means Vosk's own endpointer fired first.

The endpoint is deliberately not left to Vosk. Its endpointer can stall for
seconds after a noisy run, even in silence. Acting on the running partial
instead is not safe either, and this is worth understanding before changing it:
under a grammar the partial speculatively completes a listed phrase before the
audio supports it, so "hey there" reads as "hey rotor hazard" for five straight
blocks before settling back to "hey rotor". The bad hypothesis persists longer
than the good one, so no amount of waiting for the partial to stabilise can
separate them -- only the final can. Forcing the final once the level drops
gives the corrected text at essentially the moment speech ends.

Fragments are ignored for 1.5 s after a detection. Real phrases are never
suppressed, only stray words, so saying the phrase twice in quick succession
still reports both.

Confidence is deliberately not shown for fragments. Under a grammar the decoder
picks among only a handful of options, so it reports high confidence even on
noise (conf=1.00 on a stray "hazard" is normal). Confidence cannot be used as a
rejection threshold here; phrase structure does that job.

NAME_ONLY is tracked separately because people say "the RotorHazard timer" at
races, which is the most likely real-world false trigger. With a voice profile
enrolled, a NAME_ONLY that carries a command and scores at least
`name_only_threshold` is acted on as a wake and logged as NAME_VOICED as well.

The live status line shows a spinner, elapsed time, input level in dBFS, a bar,
and a partial-result preview. It redraws every 250 ms whether or not anything
was recognized, so a still spinner means the program is actually stuck; a blank
bar just means a quiet room. The bar is each block's loudest sample on a -70 to
0 dBFS scale, the way the Windows sound meter measures, so its length compares
with that meter and between machines. The noise floor is marked inside it: `-`
up to the floor, `#` from the floor to the peak, so the `#` part is how far the
sound stands above the room:

     -9.4 dBFS +18.6 |------------------########    |

When the peak is below the floor, the rest of the floor shows as `.`, and a `!`
in the last column means a sample reached -1 dBFS in the last 1.5 s, i.e. the
input is clipping. The numbers beside the bar are the peak in dBFS and the
average level's margin over the floor, which is what the detection thresholds
work from. A microphone whose own processing cuts the background to pure
silence (Intel Smart Sound arrays do) has a floor of -99 dBFS: nothing is marked
then, and the margin shows as `--`.

The `-` run is the room's background noise, measured from the microphone input.
The floor is taken from the last minute of audio, at a level quieter than 80%
of it, so the occasional loud sound barely moves it but a steady fan, generator
or crowd does. A long `-` run with little room left for `#` means a noisy place
or a microphone set too hot; speech standing well clear of the noise shows a
long `#` run after it. No `-` at all means the background is below -70 dBFS,
or has been cut to silence as above. Because the floor is measured from average
loudness and the bar shows peaks, which run higher, a few `#` just past the `-`
are normal even when nobody is speaking.

Every 30 seconds a LEVEL line is written to the log (not the console) with the
average, peak, and floor for that window. Over a whole race that gives a record
of how the ambient noise floor moved.

On exit, the summary reports counts and a false-accept rate per hour.

## Mic ducking

The microphone is muted while the reply is being spoken. RotorHazard speaks
through the same speakers the operator is listening to, so without this the
assistant hears its own reply and can retrigger on it. The mute starts before
the request is sent, so audio buffered during the round trip is covered too.
Muted audio is still decoded, and only a full wake phrase heard in it is
answered.

Mute is counted in blocks of audio rather than wall-clock time. For a live
microphone the two are identical, but a wav replayed faster than realtime would
otherwise have most of the file swallowed by a single short mute.

---

[Back to the README](../README.md)
