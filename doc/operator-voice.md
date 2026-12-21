# Recognizing the operator's voice

Optional, and off until a profile exists. Download the speaker model once:

    python get_model.py speaker

then enrol, on the microphone and in the place the assistant will be used --
the voice vectors carry the microphone and the surroundings as much as the
voice, so a profile made indoors will not match the field:

    python assistant.py --enroll

It listens for ten wake phrases (say the phrase and a command each time; a tone
answers each) and writes `speaker.json`. From then on every detection in the
log carries `speaker=0.712/216` -- how like the enrolled voice it was (1 is
identical) and how many frames of audio that was judged from.

With only the profile, the scores are logged and nothing is enforced. Once a
session's log shows where your own wakes score, set `speaker_threshold` (in
config.json, or `--speaker-threshold`) just below them: a wake phrase scoring
under it is then refused outright -- no tone, no window -- and logged as
`WAKE_OTHER`. Set it too high and the assistant will refuse *you*, which is why
it ships as `null`. A wake under 100 frames or over 250, or with words before
"hey", is not refused: a short one is too little audio to judge, and a long one
or one with words before it, or heard over a reply, has the timer's speech
mixed in. Delete `speaker.json` to go back to running without any
of this.

The profile also covers the "hey" going missing, which outdoors is the most
common way a command is lost. "Rotor hazard stop race" -- the name and a
command that matches, with no "hey" -- is taken as a wake when the voice scores
at least `name_only_threshold` (default 0.4; `null` turns it off), and logged
as `NAME_VOICED`. The name alone in your voice opens the listening window, as
"hey rotor hazard" alone does, but silently -- no tone, and the timer's
announcements are not held -- so mentioning RotorHazard in conversation makes
no sound. The name with words that are not a command
still opens nothing, and so does the name with more than two words before it --
"... randy to rotor hazard time" is talk, not a command. When
`speaker_threshold` is the higher of the two, it is the bar here as well: the
name without "hey" never needs less than the full wake phrase does.

---

[Back to the README](../README.md)
