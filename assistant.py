#!/usr/bin/env python
'''RotorHazard voice assistant.

Listens for "Hey RotorHazard" followed by a command in the same breath, matches
it against the declared command patterns, runs it, and has the server speak the
answer.

    "Hey RotorHazard, what version are you running"
    -> "Rotor Hazard version 4.5.0 beta 1"

The wake phrase may also be said on its own. The assistant answers with a short
tone and then treats the next thing said as the command, so both of these work:

    "Hey RotorHazard, what version are you running"
    "Hey RotorHazard" ... "what version are you running"

Two commands answer locally: 'version' reports the server version over the JSON
API, followed by this assistant's own version, and 'hear' answers from a constant so a reply proves the whole path without
depending on timer state. The rest are questions about the race -- round,
winner, previous winner, leader, result, lineup, frequencies, lap totals, co-op
race target, race time, race status, race format, the heat, the fastest lap and speed of the
race and of the whole event, and the time of day -- and each is answered by the server rather than here,
as described below. "Callout N" plays the Nth of the Run page's numbered callouts, through the
same path as the page's own play button; the list is read at startup, whenever a race is
staged, and again each time a callout is played, so an edit on the page is heard at once,
and the grammar carries only as many number words as there are callouts.

Everything above only asks questions. Starting, stopping and saving the race
change it, so they are behind --race-management-enabled and are off by default;
with the flag off they are still recognized, and answer that race management is
not enabled rather than acting, so the operator learns why nothing happened.
With it on, three things guard them. Each requires "race" immediately after the verb, so
"start" and "stop" -- which differ by about one phoneme -- never count alone.
Each is refused unless the state of the race is known and is the right one for
the action, which is most of what makes a misheard command harmless. And
stopping a race that has not yet been won is read back and waits for the
operator to say "confirm" on its own; anything else is ignored, and a window
nobody answers expires after two seconds and refuses. Deleting a pilot's last lap, and restoring it, are behind a second flag,
--race-modification-enabled, since editing the record of a race is a different
permission from running one; the delete reads the pilot's name back and waits
for the same word, the restore is the undo and asks for nothing. "Missed lap
<pilot>" or "marshal <pilot>", under the same flag, has the timer's Auto Adjust
add the passes the pilot's node missed and set its new EnterAt/ExitAt, and
"undo marshaling" takes that back; neither asks for confirmation. Those questions
are asked in the assistant's own voice rather than the server's, for the same reason the
tones are played here: the browser drains its speak queue on a heartbeat and
between utterances, so a question sent that way arrives seconds late and at no
predictable moment, which is survivable for an answer and not for a question.

A wake the recognizer half-heard is still a wake. Outdoors the "hey" is the word
it loses -- 30 utterances across the logs came out as "rotor hazard ..." and were
thrown away -- and in 9 of those the whole phrase had been in a partial moments
earlier, before the final dropped it. Those are the recognizer changing its mind
rather than the operator leaving the word out, so the listener takes the earlier
answer. It needs the full phrase to have been decoded from that utterance's own
audio, which is why this is not the same as accepting the name on its own. The
other way "hey" goes missing is by losing its /h/ and being heard as "a" or
"e", so "a rotor hazard" and "e rotor hazard" are in the grammar as phrases of
their own and count as the wake phrase; the log marks each kind so their rates
can be watched.

The operator's voice can be enrolled (--enroll writes speaker.json from ten wake
phrases). With that file present every detection is scored against it and the
score is logged. With speaker_threshold set as well, a wake phrase scoring below
it is refused outright; unset, the scores are only logged, and without the file
nothing changes at all. The profile also stands in for a lost "hey": the name
alone or with a command that matches, scoring at least name_only_threshold, is
taken as if the whole wake phrase had been said.

Only what follows the wake phrase is the command. Words heard before it are
noise or someone else talking, and are dropped.

Phrasings are declared in commands.txt, which produces both the vocabulary the
Vosk grammar is built from and the matcher, so a phrasing cannot be added to one
without the other. Adding a phrasing needs no code change; adding a new command
also needs a handler in HANDLERS below.

One command does not work that way. "What lap is <pilot> on" wants a lap number
rather than the lap count %LAP_COUNT_CALL% speaks, so it asks the server what
%LAP_COUNT% expands to -- get_callout_text returns the expansion instead of
speaking it -- and words the answer here. A handler that answers nothing means
there was no data, and the fail tone says so.

A callout that has no data to report expands to an empty string, so the browser
speaks nothing. The server used to answer those itself and no longer does, so
each command declares what to say instead and respond() sends it when the echo
comes back empty. Two of those answers describe the state of the race rather
than missing data, and are chosen from the race status the server broadcasts.
One is not a failure at all: the time-behind tokens are empty for whoever is in
front, and the answer there is "leading".

A reply may carry RotorHazard's own substitution tokens rather than a finished
string: play_callout_text runs every callout through RHData.doReplace, so a
handler can send "%WINNER_CALL%" and let the server fill it from live race state
and tidy it for speech -- a race format's trailing "3:00" becomes "3 minutes"
and "/" becomes a space. See the callout() factory. Tokens ending in _CALL come
with their own spoken prompt, so those are sent alone; the rest are given just
enough of a sentence to make sense without a screen.

Callouts are sent with the priority flag, which puts them at the front of the
browser's speak queue: an answer to something the operator just asked is worth
more than the race commentary it would otherwise wait behind, and would be stale
by the time a backlog drained.

The queue is also held from the moment the wake phrase appears in a partial,
which is earlier than a phrase can be answered from but early enough to stop the
browser talking over the operator. A priority callout carries resume_queue and
lifts the hold by itself, so only the paths that say nothing -- an unrecognized
phrase, a follow-up window that expired, a partial that was never a wake word,
and shutdown -- resume it explicitly. The browser also lifts a hold on its own
after a few seconds, so the worst a wrong guess costs is a short silence.

Because a token is one word that may speak as several, the microphone stays
muted for the length of the server's echo rather than of the text sent. A token
the server cannot fill is left in place and read out literally, so a leftover
"%" in the echo is noted in the log.

Not every token can be used this way. play_callout_text passes doReplace an
empty args dict, so anything needing a node_index -- %LAP_COUNT% and %TOTAL_TIME%
among them -- is never filled and would be spoken as the raw token.

Feedback is a short local tone -- ready, wake, ok, fail -- played before the
server answers, because an acknowledgement that waits on a network round trip and on a
browser having the right page open is not an acknowledgement. The reply is held
until the tone has finished sounding, which allows for output latency and not
just the tone's length.

The two level tests ride the measured noise floor rather than sitting at fixed
dBFS values, so the same settings suit a quiet room and an outdoor race without
being retuned. Audio is gated a few dB above the floor before it reaches the
recognizer, and a matched word must clear the higher of an absolute minimum and
the floor plus a margin -- the absolute part keeps the test meaningful when it is
very quiet, the margin keeps it meaningful when it is not. --gate still takes an
absolute level for anyone who has calibrated one, and --no-gate turns gating off.
The endpoint margin works the same way with one difference: --endpoint-margin is
a ceiling rather than a value. The margin used is a share of the gap between the
noise floor and the loudest thing recently heard, so where that gap is small the
margin shrinks to fit it. A fixed 12 dB was safe only where there was room for
it -- measured outdoors, speech peaked 18.7 dB above the floor, so floor+12 sat
under the peaks and dips inside a phrase finalized it early. It can only ever
come out lower than the setting, never more eager to finalize than before.

The thresholds actually in force are reported on the log's LEVEL line, and the
status line's bar reads dB above the noise floor rather than absolute dBFS, so an
empty bar means "no louder than the room" whatever the room is.

Eight commands name a pilot: lap count, fastest lap, fastest speed, position,
time behind, last lap, last speed and average lap. The words for the names are not listed in commands.txt
because they change with the heat -- they are worked out from the pilots seated
in the current heat, by pilot_names.py. Only that heat's pilots are loaded,
because every word in the grammar is something noise can be mistaken for. The
server fills these substitutions from a seat rather than a name, so the pilot's
id rides out with the callout and the seat is resolved there. A name two pilots
in the heat answer to is refused rather than guessed.

The heat is followed rather than polled: the server's 'current_heat' broadcast
carries the seats, and is emitted before 'race_status' when a heat changes.
Working out how a name can be said means synthesizing and decoding it, which
takes seconds, so it happens on its own thread and the finished result is applied
from the listening loop -- the grammar is only ever changed by the thread that
decodes with it, and neither the client nor the answer to the next command is
held up while it runs.

Settings come from config.json beside this program, if it is present: the server
address, the admin credentials RotorHazard now requires for play_callout_text,
and anything else the command line accepts. The address may be written without a
scheme, so "192.168.0.99:5000" means the same as "http://192.168.0.99:5000". The file supplies argparse defaults,
so an explicit argument always beats it. See config.py.

The connection is kept up rather than made once: if the timer goes away the
client retries until it returns, replaying the credentials each time, so an
outage costs the answers asked for during it rather than the rest of the
session. A send attempted while it is down is reported and returns failure --
nothing on this side raises over a lost timer, including from inside the audio
loop and the shutdown path.

On connecting, the server is asked to say "RotorHazard voice assistant
connected". That is also the credentials check: play_callout_text is a guarded
event, and a refused one comes back as a priority message rather than the echo
it asked for, so a timer wanting credentials this run does not have is found at
startup instead of the first time the operator asks something mid-race. That
case aborts; a greeting that draws no echo at all only warns.

--sim runs everything except the network: the wake word, the matcher, the tones
and the timing all behave as usual, sends succeed and echo back what was sent,
and replies are printed rather than spoken. It needs no timer and no browser.
What it cannot show is the server's own work, so a %TOKEN% comes back as itself.

Usage:
    python assistant.py
    python assistant.py --say "hey rotor hazard what version are you running"
    python assistant.py --server http://localhost:5000
    python assistant.py --config /path/to/config.json
    python assistant.py --sim
'''

import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime

import numpy as np
import requests

from wake_listener import (NAME_PHRASE, SAMPLE_RATE, TAG_NAME_ONLY, TAG_WAKE, WAKE_PHRASE,
                           WakeListener, find_model, list_devices, synth_many, synth_speech)
from console import (ERASE, IS_TTY, LEVEL_REPORT_SEC, C_DIM, C_NAME, C_OFF, C_WAKE, Logger,
                     add_listener_args, build_say_samples, meter_line)
from rh_client import (Client, DEFAULT_SERVER, LAP_EDITED_EVENT, LAPS_AUTO_ADJUSTED_EVENT,
                       RACE_LIST_EVENT, SimClient, normalize_url,
                       resolve_ipv4)
from voice_commands import build_command_set
from pilot_names import derive, load_lexicon, refine
import config
import tones

VERSION = '1.45.0'
# the oldest RotorHazard server this works with; also stated in README.md
MIN_SERVER_VERSION = '4.6.0'

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(HERE, 'models')
LOGS_DIR = os.path.join(HERE, 'logs')
COMMANDS_FILE = os.path.join(HERE, 'commands.txt')

# a reply is spoken by the browser, so the mic is muted while it plays
SECONDS_PER_WORD = 0.45
DUCK_MARGIN_SEC = 1.0
NOT_UNDERSTOOD = 'say again'

# Spoken once the connection is up. It is not only a courtesy: play_callout_text
# is a guarded event, so a callout that comes back refused is proof the timer
# wants credentials this run does not have, and that is worth finding out at
# startup rather than the first time the operator asks something mid-race.
GREETING = 'RotorHazard voice assistant connected'

# RaceStatus from RHRace.py. The values are not in the order the names suggest --
# STAGING is 3, not 1 -- so they are written out rather than assumed.
RACE_READY, RACE_RACING, RACE_DONE, RACE_STAGING = 0, 1, 2, 3

# The win status the server broadcasts alongside the race status. Only DECLARED
# means the race has been decided; a tie is not settled and overtime is still
# being flown, so neither of those is a race that can be stopped without asking.
WIN_DECLARED = 3

# What to say when a callout comes back with nothing in it.
#
# The server used to answer these itself, and stopped: every _CALL token now
# expands to an empty string when it has no data, so a command that cannot be
# answered is silent rather than explained. These put the explanation back.
#
# Two of them depend on the state of the race rather than on the absence of
# data, so they are functions of it. And 'leading' is not a failure at all: the
# time-behind tokens are empty for whoever is in front, which is the correct
# answer to how far behind they are.
NO_RACE = 'there is no race in progress'
NO_RACE_DATA = 'there is no race data available'
NO_EVENT_DATA = 'there is no data for the event'
NO_PILOT_DATA = 'there is no data for that pilot'

# Race management. Off unless asked for, and when it is off these never reach
# the grammar, so the words are not there to be misheard.
#
# The words are the problem: "start" and "stop" differ by about one phoneme, and
# both are short and common. Three things guard against that. The phrasings
# require "race" and require it to follow immediately, so neither word counts on
# its own. Stopping a race that is still being flown is read back and has to be
# confirmed. And every one of them is refused outright unless the state of the
# race is known and is the right one for the action, so the worst a misheard
# command can usually do is nothing.
RACE_COMMANDS = ('start_race', 'stop_race', 'save_race')

# Lap editing is gated separately, by --race-modification-enabled. It changes
# the record of a race rather than the running of one, and an operator who wants
# to start and stop races by voice may still want every lap change to go
# through the marshal screen. Deleting asks for confirmation, and reads the
# pilot's name back while it asks, because the name is the part most likely to
# have been misheard; restoring is the undo and asks for nothing.
MODIFY_COMMANDS = ('delete_last_lap', 'restore_last_lap', 'undo_delete',
                   'recover_lap', 'undo_recover', 'undo_recover_last')
GUARDED_COMMANDS = RACE_COMMANDS + MODIFY_COMMANDS

# What a guarded command answers when its flag is off. The command stays in the
# grammar and the matcher so that it can be recognized and refused out loud;
# taking its words out instead left the operator with a fail tone and no idea
# that the command existed but was switched off. The price is that the verbs
# are words noise can land on again -- but a stray one can only ever produce
# this sentence, never the action.
NOT_ENABLED = {
    'race_management_enabled': 'race management is not enabled',
    'race_modification_enabled': 'race modification is not enabled',
}

# The operator's voice. speaker.json, written by --enroll, holds the speaker
# vectors of a dozen of their wake phrases; when it is present every detection
# is scored against them and the score goes in the log. Nothing is enforced
# yet: the scores from a real session are what a threshold has to be chosen
# from, and until then the assistant runs exactly as it does without the file.
SPEAKER_FILE = os.path.join(HERE, 'speaker.json')
SPEAKER_MODEL = 'vosk-model-spk-0.4'
# wake phrases to collect when enrolling; each with its command is a couple of
# seconds of voice, which is what the speaker model wants
ENROLL_COUNT = 10

# What a wake that fails the voice check is logged as. Only the wake is judged:
# the confirmation word and a command in the follow-up window count only inside
# a window the wake opened, so they ride on that decision, and each is too short
# to be judged well on its own. A wake with no vector at all -- nothing to judge
# -- is let through rather than refused; locking the operator out costs more
# than the rare stranger getting in.
TAG_WAKE_OTHER = 'WAKE_OTHER'
# A wake is not refused on its voice score when the utterance is longer than this
# many frames, or has words before the wake phrase: the timer's callouts are mixed
# into it then, and pull the score down -- 342 frames with lap times in it scored
# 0.249 and refused the operator's "stop race". Nor when it is shorter than the
# minimum: too little audio to judge, the operator's own short wakes scoring
# anywhere from 0.23 to 0.52.
SPEAKER_JUDGE_MAX_FRAMES = 250
SPEAKER_JUDGE_MIN_FRAMES = 100

# What the name without the "hey" is logged as when the voice is the
# operator's and it is taken as a wake. On its own it opens the listening
# window; with words after it they have to match a command.
TAG_NAME_VOICED = 'NAME_VOICED'
# A Detection's promoted note when the name without "hey" was taken as a wake.
# The name alone then opens a silent window -- no tone, the announcements not
# held -- since in conversation "RotorHazard" is usually heard with nothing after
# it, and a tone each time it was mentioned was noise.
NAME_VOICED_NOTE = 'name in operator voice'
NAME_ONLY_THRESHOLD = 0.4
# words allowed before the name for it to count without the "hey"; more is
# someone talking, as "delete confirm randy to rotor hazard time" was. Two
# lets the tail of a callout through, as "result three rotor hazard start race"
NAME_LEAD_WORDS_MAX = 2

# What an unmatched command that more words could finish is logged as when it is
# held for the rest. "races" ... "e t won" came as two utterances, twice.
TAG_HOLD = 'HOLD'

# What an utterance heard while the mic was muted for a reply is logged as when
# it is dropped: anything without the wake phrase, and everything during a
# confirmation. The mute no longer discards the audio, so a wake phrase said over
# the end of a reply is heard whole rather than losing its first words.
TAG_MUTED = 'MUTED'


def load_speaker(path):
    '''The enrolled vectors, or None when there is no profile.'''
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as fh:
        data = json.load(fh)
    vectors = [np.asarray(v, dtype=np.float64) for v in data.get('vectors') or []]
    return vectors or None


def speaker_score(vectors, spk):
    """How like the enrolled voice an utterance was: the best cosine
    similarity against any enrolled vector, 1 being identical. Nearest rather
    than average, because the enrolment was a handful of separate phrases and
    a voice is not one point."""
    if not vectors or not spk:
        return None
    v = np.asarray(spk, dtype=np.float64)
    norm = np.linalg.norm(v)
    if norm == 0:
        return None
    return max(float(np.dot(v, e) / (norm * np.linalg.norm(e))) for e in vectors)


def timing_note(found):
    '''What the log line says about how the utterance ended, or nothing.'''
    if 'tail' not in found.result:
        return ''
    unk = found.result.get('unk', 0)
    return ' tail={:.2f}s{}'.format(found.result['tail'], ' unk={}'.format(unk) if unk else '')


def speaker_note(vectors, found):
    '''What the log line says about the voice, or nothing without a profile.'''
    score = speaker_score(vectors, found.result.get('spk'))
    if score is None:
        return ''
    return ' speaker={:.3f}/{}'.format(score, found.result.get('spk_frames', 0))


# Spoken numbers for the callout slot, in order, so NUMBER_WORDS[n - 1] says n.
# Thirty is plenty: the slot only ever holds as many as there are callouts.
NUMBER_WORDS = (['one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine',
                 'ten', 'eleven', 'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen',
                 'seventeen', 'eighteen', 'nineteen', 'twenty']
                + ['twenty ' + w for w in ('one', 'two', 'three', 'four', 'five', 'six',
                                          'seven', 'eight', 'nine')] + ['thirty'])
NUMBER_VALUES = {word: n for n, word in enumerate(NUMBER_WORDS, 1)}
# "one" is the same sound as "won", which is already in the grammar for "who
# won", and the decoder picks "won" for it every time. So "callout won" is
# callout one: the slot takes both, and "callout" in front is what keeps this
# from touching "who won".
NUMBER_VALUES['won'] = 1


def number_words(count):
    '''The slot values that say 1 through count.'''
    return NUMBER_WORDS[:count] + (['won'] if count else [])


# Words that sound like a number and get taken for one once it is in the
# grammar. "Last lap for David" decoded as "last lap four" with the name gone:
# the decoder, given "four" and nothing for "for", stretched the number over the
# start of the name. Each decoy goes into the grammar alongside its number, in
# no pattern, so the filler word has somewhere to land and is then skipped as
# filler. A stray one from noise is a lone word that nothing acts on.
NUMBER_DECOYS = {'four': 'for', 'two': 'to'}

# The numbers a test count can go to: one to ten always, and the callout
# numbers past ten when there are more callouts than that. A slot of its own,
# so counting works on a timer with no callouts at all.
COUNT_NUMBERS_MIN = 10


def decoy_words(count):
    '''The decoys for the numbers currently in the grammar.'''
    return [NUMBER_DECOYS[w] for w in NUMBER_WORDS[:count] if w in NUMBER_DECOYS]
# words must stay together here too, but nothing is gated on it
CONTIGUOUS_COMMANDS = GUARDED_COMMANDS + ('callout',)

# the one word that commits a confirmation. Nothing cancels one, because
# cancelling is what happens by default: any other utterance, or none at all,
# ends the window without acting. Long enough to be poor material for a false
# decode, and unlike "yes" it is not something said in passing near a timer.
CONFIRM_WORD = 'confirm'

# The confirmation word is deliberately not the last thing in the prompt. The
# microphone is muted while a reply is spoken, but a mute that ends early leaves
# the tail of it audible, and the tail is what a prompt ending "say confirm"
# would offer: the assistant would hear its own prompt say the word and stop the
# race with nobody having spoken. With the word in the middle, anything the
# microphone catches carries other words with it, and only the word entirely on
# its own is taken as an answer.
CONFIRM_STOP = 'Say confirm to stop the race.'
# a race format with this in its name, in any case, is stopped without asking:
# a practice run has no result worth protecting
PRACTICE_WORD = 'practice'
# the pilot's spoken name goes in the middle for the same reason
CONFIRM_DELETE = 'Say confirm to delete the last lap for {}.'

# How long to wait for the answer, once the question has finished being asked.
# Short on purpose. The operator has just been asked a direct question and is
# either going to answer it or not; a window that stays open longer only widens
# the chance of something else being decoded as the answer, and leaves a race
# that was not meant to be stopped waiting to find out.
# How long to wait for a save to finish before staging the next race. The two
# are separate events and the server handles each in its own task, so sending
# them together is a race: with laps recorded, staging that arrives first finds
# the timer still in the finished state and does nothing at all, silently.
SAVE_WAIT_SEC = 3.0

CONFIRM_WAIT_SEC = 3.0

# How far past that an answer already being spoken may run. The window closes on
# a clock, but the recognizer only reports a word once the silence after it says
# the word is over, which lands the answer a few hundred milliseconds after it
# was said. Measured: "confirm" spoken inside the window, decoded 473 ms after
# the window had closed, three times running. So an utterance in progress holds
# the window open until it has been heard -- but only this much longer, or a
# recognizer that never finishes would hold the race open with it.
CONFIRM_GRACE_SEC = 1.5

# How fast the confirmation is spoken, on the speech engine's own scale: -10 to
# 10, 0 being its normal pace and the steps roughly geometric. Faster than normal
# because the operator is flying and already knows what the question is going to
# be -- what they are waiting for is the end of it, so they can answer.
CONFIRM_RATE = 2

# The voice the confirmation is asked in. Matched as a substring, so this finds
# "Microsoft Zira Desktop" without depending on the full name, and falls back to
# whatever the engine defaults to when nothing matches. Zira because it is what
# the browser uses for the timer's own speech, and one voice asking the
# questions and answering them is less to take in while flying.
CONFIRM_VOICE = 'zira'

# How long after the server echoes a callout the browser actually starts
# speaking it. Two to four seconds, measured against a real timer, and it is not
# something this side can observe or shorten: the browser drains its speak queue
# on the server's heartbeat and only between utterances, so a prompt sent during
# a race waits for the heartbeat and for whatever is being said to finish. That
# is why the confirmation is asked locally instead, and this is only what the
# fallback has to allow for when local speech is not available.
SPEAK_START_SEC = 4.0

# what the operator hears when a race-management command cannot be acted on. A
# tone rather than a sentence: it is the same answer every time, it arrives
# instantly, and there is nothing useful to add while flying.
NO_ACTION = None


def when_no_leader(ctx):
    racing = ctx.get('race_status') in (RACE_RACING, RACE_DONE)
    return 'no one is leading' if racing else NO_RACE


def when_no_result(ctx):
    if ctx.get('race_status') == RACE_RACING:
        return 'the race is in progress'
    return NO_RACE_DATA


def when_no_pilot_data(ctx):
    '''"No data for that pilot" only when there is data for anyone.

    A pilot's token comes back empty both when the pilot has nothing yet and
    when there is no race at all, and the second should not be blamed on the
    pilot. %RACE_STATUS% is empty exactly when the timer is idle with no last
    race to fall back on, which is the no-race-at-all case; one more round
    trip, taken only on the path where the answer was already empty.
    '''
    state = ctx['client'].ask('%RACE_STATUS%', ctx['args'].timeout)
    if state is not None and not state.strip():
        return NO_RACE_DATA
    return NO_PILOT_DATA


def when_no_event_pilot_data(ctx):
    '''The same for the event-wide pilot tokens, against the event's own data.'''
    best = ctx['client'].ask('%FASTEST_EVENT_LAP%', ctx['args'].timeout)
    if best is not None and not best.strip():
        return NO_EVENT_DATA
    return NO_PILOT_DATA

# How long a pause taken on a partial is held when nothing comes of it. Shorter
# than the server's own SPEAK_QUEUE_PAUSE_TIMEOUT_SECS so that in normal running
# this side is what lifts the pause, leaving the server's timeout as the backstop
# it was meant to be rather than the usual path.
PAUSE_HOLD_SEC = 3.0

# blocks of silence required before the recognizer's grammar may be replaced
QUIET_TO_SWAP_BLOCKS = 2

# how long to wait at startup for the heat's pilot names before listening. Worth
# waiting for: a command spoken before they arrive cannot name a pilot, and the
# phrase falls through to whichever command needs no name, which answers the
# wrong question rather than failing.
PILOT_LOAD_WAIT_SEC = 20.0

# and for the callout list, which is asked for in the same request. Short,
# because by the time the heat's names have been derived the reply has all but
# always arrived; the wait only runs its course when no callouts are defined,
# since the server then sends nothing at all rather than an empty list.
CALLOUT_LOAD_WAIT_SEC = 2.0

# How long "callout N" waits for a fresh copy of the list before using the one it
# has. The page saves an edit without telling anyone, so the list is asked for
# each time a callout is played; the reply normally takes tens of milliseconds.
CALLOUT_FRESH_WAIT_SEC = 1.0

# a beat between the acknowledgement tone finishing and the reply starting. With
# no gap the two run together and sound rushed, and the browser's own delay in
# starting to speak cannot be measured from here, so this is tuned by ear.
REPLY_GAP_SEC = 0.15

# After the wake phrase is heard on its own, the next utterance is taken as the
# command without needing the wake word again. The wake tone promises exactly
# this, and it lets the operator say "Hey RotorHazard", hear that it is
# listening, and then give the command -- rather than having to fit both into
# one breath while flying.
#
# The time to *start* speaking: a command already being said when it runs out
# is waited for, so a long question is not cut off for taking long to say. 3 s
# of the old 5 s window went unused in every follow-up in the field logs once
# the time to say the command was taken out. Kept within RotorHazard's 5 s
# SPEAK_QUEUE_PAUSE_TIMEOUT_SECS, which bounds how long the announcements can be
# held for it.
FOLLOW_UP_SEC = 3.0


def duck_seconds(text):
    return len(text.split()) * SECONDS_PER_WORD + DUCK_MARGIN_SEC


def speakable_version(version):
    '''Render a version string so text-to-speech says it sensibly.

    "4.5.0-beta.1" reads as "4.5.0 beta 1"; the numeric part is left alone
    because speech engines already handle dotted numbers.
    '''
    head, _, tail = version.partition('-')
    if not tail:
        return head
    return '{} {}'.format(head, tail.replace('.', ' ').replace('-', ' '))


def cmd_version(ctx, slots):
    '''Speak the server version, from the read-only JSON API, then this assistant's.'''
    own = 'voice assistant version {}'.format(speakable_version(VERSION))
    return '{}, {}'.format(server_version(ctx), own)


def server_version(ctx):
    '''The server's version as a phrase, or what stopped it being fetched.'''
    if ctx['args'].sim:
        # the only command that reaches the server outside the SocketIO client,
        # so it is also the only one that has to know about simulation
        return 'server version not available in simulation'
    try:
        version = fetch_server_version(ctx['server'], ctx.get('auth'))
    except Exception as ex:
        ctx['log'].write('ERROR', 'version fetch failed: {}'.format(ex), echo=False)
        return 'could not reach the timer'
    if not version:
        return 'the timer did not report a version'
    return 'Rotor Hazard version {}'.format(speakable_version(version))


def fetch_server_version(server, auth):
    '''The server's release version from the JSON API, None if it gives none.
    Raises if the server cannot be read.'''
    url = server.rstrip('/') + '/api/status'
    payload = requests.get(url, timeout=5, auth=auth).json()
    return payload.get('status', {}).get('server_info', {}).get('release_version')


def version_numbers(version):
    '''"4.6.0-beta.1" as (4, 6, 0), or None if it does not start that way. The
    suffix is dropped, so a beta of a release counts as that release.'''
    match = re.match(r'v?(\d+)\.(\d+)(?:\.(\d+))?', str(version).strip())
    return tuple(int(n or 0) for n in match.groups()) if match else None


def server_version_warning(version):
    '''What to warn about the server's version, or None when it is new enough.'''
    numbers = version_numbers(version) if version else None
    if numbers is None:
        return ('could not check the RotorHazard server version; '
                '{} or later is required'.format(MIN_SERVER_VERSION))
    if numbers < version_numbers(MIN_SERVER_VERSION):
        return ('RotorHazard server version {} is too old; '
                '{} or later is required'.format(version, MIN_SERVER_VERSION))
    return None


def cmd_hear(ctx, slots):
    '''Confirm the whole path is working, end to end.

    Deliberately answers from a constant rather than asking the server anything:
    a reply proves the wake word was heard, the command matched, the server
    accepted it and the browser spoke it, without depending on any timer state.
    '''
    return 'Yes, I can hear you'


# Said when a command ends on "for" and naming a pilot after it would make it
# a pilot command: the name was said and not heard. Answering the version with
# no pilot instead gave the race's fastest speed, for Randy, four times over to
# "what was the fastest speed for Wagz".
MISSED_PILOT = "I didn't catch the pilot's name"
DANGLING_WORD = 'for'
# words that can follow the name and still leave "for" dangling: "how many laps
# for ... today" lost the name as surely as "fastest speed for ..." did
DANGLING_TAIL = ('today', 'tonight', 'event')

TEST_COUNT_DEFAULT = 3


def cmd_test(ctx, slots):
    '''"Testing" and a count, to three or to the number given.'''
    count = NUMBER_VALUES.get(slots.get('count'), TEST_COUNT_DEFAULT)
    return 'Testing {}'.format(', '.join(str(n) for n in range(1, count + 1)))


NOTHING_TO_REPEAT = 'there is nothing to repeat'
NOT_REPEATED = 'only questions can be repeated'


def cmd_repeat(ctx, slots):
    '''Run the last command again, if it was one that only asks.

    Run again rather than replayed, so a value that has moved on -- the race
    clock, the leader -- is answered as it is now. A command that changes the
    race is never repeated, nor is anything after one until another question.
    '''
    last = ctx.get('last_command')
    if last is None:
        return NOTHING_TO_REPEAT
    command, last_slots = last
    if command.name in GUARDED_COMMANDS:
        return NOT_REPEATED
    ctx['log'].write('REPEAT', 'name={} slots={}'.format(command.name, last_slots), echo=False)
    return command.handler(ctx, last_slots)


def cmd_meaning_of_life(ctx, slots):
    """The answer. Spoken by the timer like any other reply, so it is heard
    where the operator is, and read as a number rather than two digits."""
    return '42'


def seated_pilot_ids(payload):
    """The pilot ids seated in a 'current_heat' payload, in seat order."""
    seats = (payload or {}).get('heatNodes') or {}
    ids = []
    for index in sorted(seats, key=lambda k: int(k)):
        pilot_id = (seats[index] or {}).get('pilot_id')
        if pilot_id and pilot_id not in ids:
            ids.append(pilot_id)
    return ids


def fetch_pilots(ctx, wanted):
    """Look up the named pilots, for the phonetic spellings.

    The 'current_heat' event gives seats and callsigns but no phonetic, and the
    phonetic is the one field set specifically so a name is said correctly, so
    it is worth the one request. Unauthenticated, as with cmd_version.
    """
    if not wanted:
        return []
    url = ctx['server'].rstrip('/') + '/api/pilot/all'
    found = requests.get(url, timeout=ctx['args'].timeout, auth=ctx.get('auth')).json()
    by_id = {entry.get('id'): entry for entry in (found.get('pilots') or [])}
    pilots = []
    for pilot_id in wanted:
        entry = by_id.get(pilot_id) or {}
        pilots.append({'id': pilot_id, 'callsign': entry.get('callsign') or '',
                       'name': entry.get('name') or '', 'phonetic': entry.get('phonetic') or ''})
    return pilots


class Action():
    """Something to do to the race, rather than something to say about it.

    A handler returns one of these instead of text when the command changes the
    race. run is called to carry it out; confirm, when set, is spoken first and
    the action waits for the operator to say the confirmation word.

    What run returns decides what the operator hears. Nothing (or True) means
    done and say nothing: the acknowledgement tone has already sounded, and the
    server announces staging, the race and the win in its own voice -- talking
    over the staging tones to say "starting race" would be worse than saying
    nothing at all. False means it could not be done, and the fail tone says so.
    A string is spoken, for the edits the server reports back on, where the
    operator needs to hear which lap went.
    """

    def __init__(self, run, confirm=None):
        self.run = run
        self.confirm = confirm


def race_in_progress(ctx):
    """Whether a race is being flown right now.

    Staging counts. The race has been committed to and the tones are running, so
    it is not a moment to start another one or to save the last.
    """
    return ctx.get('race_status') in (RACE_STAGING, RACE_RACING)


def race_state_known(ctx):
    """Whether the state of the race is known at all.

    Every race-management command needs this, and none of them guesses: the
    assistant asks for race_status at startup and the server broadcasts every
    change, so not knowing means a broadcast was missed, and acting on a race
    whose state was missed is exactly the case worth refusing.
    """
    return ctx.get('race_status') is not None


def cmd_start_race(ctx, slots):
    """Start the race, or refuse if one is already running.

    stage_race is the whole of starting a race: the server runs the staging
    sequence and the race begins at the end of it, so "start race" and "stage
    race" are one command with two phrasings rather than two commands.

    A finished race that has not been saved yet is saved first, and the staging
    waits for that to finish. Staging cannot be relied on to deal with it:
    RHRace.stage() clears a finished race only when no laps were recorded, and
    otherwise refuses to start at all -- silently, since it simply falls past the
    "only initiate staging if ready" test. So a race with laps needs the save to
    have completed and the timer to be back at ready before staging is sent, and
    the two events cannot just be sent together: the server handles each in its
    own task, and the staging was arriving while the save was still writing to
    the database.

    Waiting blocks the listening thread for as long as the save takes, which is
    why it is bounded. Audio is queued rather than dropped while it waits, and a
    save that never reports back leaves the race unstarted rather than leaving
    the assistant deaf.

    No confirmation. Starting a race that should not have started is undone by
    stopping it, and with the previous race saved rather than discarded there is
    nothing a start that was not wanted can take away.
    """
    if not race_state_known(ctx) or race_in_progress(ctx):
        return NO_ACTION
    client = ctx['client']
    save_first = ctx.get('race_status') == RACE_DONE

    def run():
        if save_first:
            client.emit('save_laps')
            # the server broadcasts race_status as the save finishes, so this is
            # waiting for the timer to say it is ready rather than guessing
            deadline = time.monotonic() + SAVE_WAIT_SEC
            while ctx.get('race_status') != RACE_READY and time.monotonic() < deadline:
                time.sleep(0.05)
            if ctx.get('race_status') != RACE_READY:
                return False
        client.emit('stage_race')
        return True

    return Action(run)


def cmd_stop_race(ctx, slots):
    """Stop the race, confirming first unless it has already been won.

    Confirmation is what stands between a misheard word and a ruined heat, and
    it is asked for exactly when it is worth the delay it costs. A race the
    server has declared won is over in every sense except the timer's, so
    stopping it takes nothing away and is done at once, and so is a race in
    Practice Mode, which is not saved, or whose format has "practice" in its
    name. Declared is the only
    win status that counts: a tie is not settled and overtime is still being
    flown. A race still being flown is not, and
    the prompt reads the action back so a "start" heard as a "stop" is caught by
    the operator's own ear rather than by the timer.
    """
    if not race_state_known(ctx) or not race_in_progress(ctx):
        return NO_ACTION
    run = lambda: ctx['client'].emit('stop_race')
    if ctx.get('winner_declared'):
        return Action(run)
    if in_practice_mode(ctx):
        ctx['log'].write('CONFIRM', 'not asked: practice mode', echo=False)
        return Action(run)
    if is_practice_format(ctx):
        ctx['log'].write('CONFIRM', 'not asked: practice format', echo=False)
        return Action(run)
    return Action(run, confirm=CONFIRM_STOP)


def in_practice_mode(ctx):
    '''Whether the Run page has Practice Mode selected: a heat broadcast has
    arrived and named no heat. Races are not saved then.'''
    return bool(ctx.get('heat_known')) and ctx.get('heat_id') is None


def is_practice_format(ctx):
    '''Whether the current race format's name contains PRACTICE_WORD, any case.'''
    name = ctx['client'].ask('%RACE_FORMAT%', ctx['args'].timeout)
    return bool(name) and PRACTICE_WORD in name.lower()


def cmd_save_race(ctx, slots):
    """Save the finished race, or refuse if there is nothing to save.

    Only from the finished state, which is where the server keeps a race whose
    laps have not been written yet: saving clears the laps and returns the timer
    to ready, so a second save has nothing to work on and a save during a race
    would cut it short. Both are refused here rather than left to the server,
    which would accept the first and quietly ignore the second.
    """
    if not race_state_known(ctx) or race_in_progress(ctx):
        return NO_ACTION
    if ctx.get('race_status') != RACE_DONE:
        return NO_ACTION
    return Action(lambda: ctx['client'].emit('save_laps'))


def race_has_laps(ctx):
    """Whether there is a race whose laps can be edited: one being flown, or one
    finished and not yet saved. Before staging there are no laps, and after a
    save they belong to the database rather than to the current race."""
    return ctx.get('race_status') in (RACE_RACING, RACE_DONE)


DELETE_EVENT, RESTORE_EVENT = 'delete_last_lap', 'restore_last_deleted_lap'
DELETED, RESTORED = 'Deleted lap {} for {}', 'Restored lap {} for {}'


def lap_edit(ctx, event, pilot_id, spoken, done):
    """Ask the server to edit one pilot's laps, and return what to say about it.

    The server resolves which lap is "last" at the moment it acts, so nothing is
    computed here that a crossing could make stale on the way, and it replies
    to this socket with the lap number it acted on -- as the Run page numbers
    it -- or None when there was nothing to act on. That reply is what gets
    spoken, as done with the number and the name filled in, so the operator
    hears which lap went and not merely that something did. No reply, or a
    reply with no number, is a refusal and gets the fail tone; before the reply
    existed, a delete the server declined sounded exactly like one it did.

    A delete that went through is remembered, so that "undo" needs no name;
    a restore that went through forgets it, so that "undo" said twice does not
    restore a second lap nobody asked about.
    """
    reply = ctx['client'].request(event, {'pilot_id': pilot_id}, LAP_EDITED_EVENT,
                                  ctx['args'].timeout)
    number = reply.get('lap_number') if isinstance(reply, dict) else None
    if number is None:
        return False
    ctx['last_deleted'] = (pilot_id, spoken) if event == DELETE_EVENT else None
    return done.format(number, spoken)


def pilot_lap_action(event, done, confirm=None):
    """Make a handler that edits the pilot named in the phrase, through lap_edit.

    confirm, if given, is a prompt with one slot for the pilot's spoken name:
    the name is the part of the command most likely to have been misheard, so
    the question reads it back before anything is deleted.
    """
    def handler(ctx, slots):
        if not race_has_laps(ctx):
            return NO_ACTION
        pilot_id, refusal = resolve_pilot(ctx, slots)
        if refusal:
            return refusal
        spoken = ctx.get('pilot_spoken', {}).get(pilot_id) or slots.get('pilot', 'that pilot')
        return Action(lambda: lap_edit(ctx, event, pilot_id, spoken, done),
                      confirm=confirm.format(spoken) if confirm else None)
    return handler


def cmd_undo_delete(ctx, slots):
    """Restore the lap most recently deleted by voice, for whoever it was.

    Only a delete this assistant made counts: the pilot comes from what it
    remembers, not from the timer, so a lap deleted from the marshal screen is
    not what "undo" undoes. With nothing remembered there is nothing to undo,
    and the fail tone says so.
    """
    if not race_has_laps(ctx) or not ctx.get('last_deleted'):
        return NO_ACTION
    pilot_id, spoken = ctx['last_deleted']
    return Action(lambda: lap_edit(ctx, RESTORE_EVENT, pilot_id, spoken, RESTORED))


AUTO_ADJUST_EVENT, UNDO_AUTO_ADJUST_EVENT = 'auto_adjust_laps', 'undo_auto_adjust'
# the server's reason when a live auto adjust found no pass to add
NO_MISSED_LAP = 'no_missed_lap'
NO_MISSED_LAP_FOUND = 'No missed lap found for {}'
NOT_IN_SAVED_RACE = '{} was not in the last saved race'
NO_SAVED_RACE = 'There is no saved race'


def lap_count_words(n):
    return '1 lap' if n == 1 else '{} laps'.format(n)


def lap_seconds_words(times_ms):
    """Lap times as said, to a tenth: '23.4 seconds', '23.4 and 25.1 seconds'."""
    words = ['{:.1f}'.format(t / 1000.0) for t in times_ms]
    if len(words) > 1:
        words = [', '.join(words[:-1]) + ' and ' + words[-1]]
    return '{} seconds'.format(words[0])


def recovered_words(added, recovered, spoken):
    """What to say about laps a live auto adjust added.

    recovered is the server's list of the inserted laps with their numbers and
    times; a server that does not send it gets the count alone.
    """
    times = [lap.get('lap_time') for lap in recovered
             if isinstance(lap, dict) and isinstance(lap.get('lap_time'), (int, float))]
    if len(times) != added:
        return 'Recovered {} for {}'.format(lap_count_words(added), spoken)
    number = recovered[0].get('lap_number') if added == 1 else None
    if isinstance(number, int) and number > 0:
        head = 'Recovered lap {} for {}'.format(number, spoken)
    else:
        head = 'Recovered {} for {}'.format(lap_count_words(added), spoken)
    return '{}, {}'.format(head, lap_seconds_words(times))


def auto_adjust(ctx, event, target, pilot_id, spoken):
    """Ask the server to auto adjust a pilot's laps, or undo it, and return what
    to say about it.

    target is the payload naming what to adjust: {'pilot_id': id} for the
    pilot's seat in the current race, {'pilotrace_id': id} for their run in a
    saved race. While racing the server adds the passes the seat has no lap for
    and sets the new EnterAt/ExitAt on the node; once stopped, or for a saved
    run, it replaces the laps. A reply with no enter_at changed nothing: the
    reason is logged, and anything but no missed lap is a refusal and gets the
    fail tone.

    An adjust that went through is remembered, so that "undo marshaling" needs
    no name; an undo forgets it.
    """
    reply = ctx['client'].request(event, target, LAPS_AUTO_ADJUSTED_EVENT, ctx['args'].timeout)
    if not isinstance(reply, dict):
        ctx['log'].write('MARSHAL', '{} {} for {}: no reply'.format(event, target, spoken), echo=False)
        return False
    if reply.get('enter_at') is None:
        reason = reply.get('reason')
        ctx['log'].write('MARSHAL', '{} {} for {}: not done, reason={}'.format(
            event, target, spoken, reason), echo=False)
        if event == AUTO_ADJUST_EVENT and reason == NO_MISSED_LAP:
            return NO_MISSED_LAP_FOUND.format(spoken)
        return False
    added = reply.get('laps_added') or 0
    recovered = reply.get('recovered_laps') or []
    ctx['log'].write('MARSHAL', '{} {} for {}: mode={} enter_at={} exit_at={} lap_count={} '
                     'laps_added={} recovered={}'.format(
                         event, target, spoken, reply.get('mode'), reply.get('enter_at'),
                         reply.get('exit_at'), reply.get('lap_count'), added,
                         [(lap.get('lap_number'), lap.get('lap_time')) for lap in recovered
                          if isinstance(lap, dict)]),
                     echo=False)
    if event == UNDO_AUTO_ADJUST_EVENT:
        if ctx.get('last_adjusted') and ctx['last_adjusted'][0] == target:
            ctx['last_adjusted'] = None
        if added < 0 and reply.get('mode') == 'recover':
            return 'Removed recovered {} for {}'.format('lap' if added == -1 else 'laps', spoken)
        return 'Undid marshaling for {}'.format(spoken)
    ctx['last_adjusted'] = (target, pilot_id, spoken)
    if reply.get('mode') == 'replace':
        return 'Re-marshaled {}, {}'.format(spoken, lap_count_words(reply.get('lap_count') or 0))
    if added > 0:
        return recovered_words(added, recovered, spoken)
    return NO_MISSED_LAP_FOUND.format(spoken)


def last_saved_runs(ctx):
    """The pilot runs of the most recently saved race, as {pilot_id: pilotrace_id},
    or None if the list did not come back. Empty when nothing has been saved.

    Most recent is the highest race id: ids are given out in saving order, and
    the list is grouped by heat and round, which is not.
    """
    reply = ctx['client'].request('load_data', {'load_types': ['race_list']}, RACE_LIST_EVENT,
                                  ctx['args'].timeout)
    if not isinstance(reply, dict):
        return None
    latest_id, runs = None, {}
    for heat in (reply.get('heats') or {}).values():
        for race in ((heat or {}).get('rounds') or {}).values():
            race_id = (race or {}).get('race_id')
            if race_id is None or (latest_id is not None and race_id <= latest_id):
                continue
            latest_id = race_id
            runs = {run.get('pilot_id'): run.get('pilotrace_id')
                    for run in race.get('pilotraces') or [] if isinstance(run, dict)}
    ctx['log'].write('MARSHAL', 'last saved race={} runs={}'.format(latest_id, runs), echo=False)
    return runs


def saved_auto_adjust(ctx, event, ids, spoken):
    """auto_adjust for the named pilot's run in the last saved race.

    ids are every pilot the name could mean, in the current heat or the heat
    last raced; the saved race decides which one it is.
    """
    runs = last_saved_runs(ctx)
    if runs is None:
        return False
    if not runs:
        return NO_SAVED_RACE
    found = [pilot_id for pilot_id in ids if runs.get(pilot_id) is not None]
    if not found:
        return NOT_IN_SAVED_RACE.format(spoken)
    if len(found) > 1:
        return 'more than one pilot answers to that name'
    return auto_adjust(ctx, event, {'pilotrace_id': runs[found[0]]}, found[0], spoken)


def pilot_auto_adjust(event):
    """Make a handler that auto adjusts, or undoes it for, the pilot named in the
    phrase. No confirmation: either one can be undone.

    The current race when there is one, flying or stopped and not yet saved;
    otherwise, with no race staging or flying, the last saved race. Saving
    usually moves the timer on to the next heat, so the name is looked for among
    the pilots of the heat last raced as well as the current heat's.
    """
    def handler(ctx, slots):
        if race_has_laps(ctx):
            pilot_id, refusal = resolve_pilot(ctx, slots)
            if refusal:
                return refusal
            spoken = ctx.get('pilot_spoken', {}).get(pilot_id) or slots.get('pilot', 'that pilot')
            return Action(lambda: auto_adjust(ctx, event, {'pilot_id': pilot_id}, pilot_id, spoken))
        if not race_state_known(ctx) or race_in_progress(ctx):
            return NO_ACTION
        form = slots.get('pilot')
        ids = []
        for pilot_id in (ctx.get('raced_forms') or {}).get(form, []) + \
                ctx.get('pilot_forms', {}).get(form, []):
            if pilot_id not in ids:
                ids.append(pilot_id)
        if not ids:
            return 'I do not know that pilot'
        spoken = (ctx.get('raced_spoken') or {}).get(ids[0]) or \
            ctx.get('pilot_spoken', {}).get(ids[0]) or form or 'that pilot'
        return Action(lambda: saved_auto_adjust(ctx, event, ids, spoken))
    return handler


def cmd_undo_recover_last(ctx, slots):
    """Undo the auto adjust most recently made by voice, for whoever it was: in
    the current race while it has laps, or in a saved run while no race is
    staging or flying."""
    if not ctx.get('last_adjusted'):
        return NO_ACTION
    target, pilot_id, spoken = ctx['last_adjusted']
    if 'pilotrace_id' in target:
        if not race_state_known(ctx) or race_in_progress(ctx):
            return NO_ACTION
    elif not race_has_laps(ctx):
        return NO_ACTION
    return Action(lambda: auto_adjust(ctx, UNDO_AUTO_ADJUST_EVENT, target, pilot_id, spoken))


def disabled(flag):
    """Make a handler that explains a guarded command is switched off."""
    def handler(ctx, slots):
        return NOT_ENABLED[flag]
    return handler


def cmd_callout(ctx, slots):
    """Play one of the Run page's numbered callouts.

    The text is sent as the page's play button sends it, through the same
    play_callout_text, so its %TOKEN%s are filled in by the server exactly as
    they would be from the page. A number past the end of the list -- which the
    grammar should not produce, since the slot only holds the numbers that
    exist -- gets the fail tone rather than silence. The list is asked for afresh first,
    so an edit made on the page since the last staging is what plays.
    """
    n = NUMBER_VALUES.get(slots.get('number'), 0)
    if ctx.get('refresh_callouts'):
        ctx['refresh_callouts']()
    texts = ctx.get('callouts') or []
    if not 1 <= n <= len(texts):
        return NO_ACTION
    return texts[n - 1]


def resolve_pilot(ctx, slots):
    """The id of the pilot named in the phrase, or (None, what to say instead).

    A name two pilots in the heat answer to is refused rather than guessed:
    naming the wrong pilot's lap is worse than asking again.
    """
    ids = ctx.get('pilot_forms', {}).get(slots.get('pilot'), [])
    if not ids:
        return None, 'I do not know that pilot'
    if len(ids) > 1:
        return None, 'more than one pilot answers to that name'
    return ids[0], None


def cmd_pilot_lap_number(ctx, slots):
    """Say which lap a pilot is on, as a lap number rather than a count.

    Every other command hands a callout to the server and lets it speak the
    expansion, but that only ever produces the server's own wording:
    %LAP_COUNT_CALL% says "5 laps", which answers how many are finished rather
    than which one is being flown. get_callout_text expands the bare
    %LAP_COUNT% and returns it here instead of speaking it, so the number can be
    worded as a lap number.

    The number is the completed count as the leaderboard reports it, not that
    plus one.

    Which lap someone is on is only a question while they are flying, so
    anything other than a race actually running is answered as no race rather
    than with a number: a finished race has no lap being flown, and a staged one
    has not started. The lap-count commands are not treated this way, because
    how many laps a pilot finished is still a fair question afterwards. A status
    that never arrived is left alone and the value decides, rather than refusing
    to answer over a broadcast that was missed.

    No data during a race means no answer: the handler returns nothing and the
    caller sounds the fail tone, which says "there is nothing there" faster and
    more clearly than a sentence would while flying.
    """
    pilot_id, refusal = resolve_pilot(ctx, slots)
    if refusal:
        return refusal
    status = ctx.get('race_status')
    if status is not None and status != RACE_RACING:
        return NO_RACE
    value = ctx['client'].ask('%LAP_COUNT%', ctx['args'].timeout, {'pilot_id': pilot_id})
    value = (value or '').strip()
    if not value or '%' in value:
        return None
    return 'Lap {}'.format(value)


def pilot_callout(text, if_empty=when_no_pilot_data):
    """Make a handler for a callout about the pilot named in the phrase.

    The server fills the per-pilot substitutions from a seat rather than a name,
    so the id goes out with the callout and the seat is resolved there. A name
    two pilots in the heat answer to is refused rather than guessed: naming the
    wrong pilot's lap is worse than asking again.
    """
    def handler(ctx, slots):
        pilot_id, refusal = resolve_pilot(ctx, slots)
        if refusal:
            return refusal
        ctx['pilot_id'] = pilot_id
        ctx['if_empty'] = if_empty
        return text
    return handler


def callout(text, if_empty=None):
    """Make a handler that asks the server to speak one fixed callout.

    Most queries are answered this way rather than by fetching values over the
    JSON API, because play_callout_text runs every callout through
    RHData.doReplace: the server fills its own %TOKEN% names from live race state
    and tidies the result for speech. Doing the same here would duplicate logic
    the server owns and would lose the tidying.

    A token the server cannot fill is left in the text and spoken literally, so
    respond() flags any leftover % in the echo to the log.

    if_empty is what to say when the callout expands to nothing: a string, or a
    function of ctx for the answers that depend on the state of the race.
    """
    def handler(ctx, slots):
        ctx['if_empty'] = if_empty
        return text
    return handler


NO_PILOTS = 'there are no pilots in the current heat'
NO_HEAT = 'no heat is selected'
PRACTICE_MODE = 'practice mode is selected'


def unless_practice(handler, answer):
    '''Wrap a handler to give answer instead while Practice Mode is selected.'''
    def wrapped(ctx, slots):
        if in_practice_mode(ctx):
            return answer
        return handler(ctx, slots)
    return wrapped


def checked_callout(text, token, if_empty, empty_values=()):
    """Make a handler for a callout with wording around one token.

    The fallback in callout() only fires when the whole echo is empty, and here
    the wording never is: with no heat or no pilots in it, "The lineup is" was
    spoken on its own. So the token is asked for first, and if_empty said
    instead when it has nothing -- or one of empty_values, compared without
    case, for a token the server fills with a word meaning none. No answer at
    all leaves the callout as it was.
    """
    empties = set(v.lower() for v in empty_values)

    def handler(ctx, slots):
        value = ctx['client'].ask(token, ctx['args'].timeout)
        if value is not None and (not value.strip() or value.strip().lower() in empties):
            return if_empty(ctx) if callable(if_empty) else if_empty
        return text
    return handler


# phrasings live in commands.txt; this maps each command name to its code
HANDLERS = {
    'version': cmd_version,
    'hear': cmd_hear,
    'repeat': cmd_repeat,
    'test': cmd_test,
    'test_count': cmd_test,
    # the _CALL tokens already carry their own spoken prompt -- "Round 3",
    # "Winner is ...", "... is leading" -- so those need no wording added here.
    # The rest are bare values and are given just enough of a sentence to be
    # understood without seeing a screen.
    'race_format': unless_practice(callout('The current race format is %RACE_FORMAT%'),
                                   'The current race format is practice mode'),
    'round': callout('%ROUND_CALL%', NO_RACE),
    'winner': callout('%WINNER_CALL%', NO_RACE_DATA),
    'previous_winner': callout('%PREVIOUS_WINNER_CALL%', NO_RACE_DATA),
    'leader': callout('%LEADER_CALL%', when_no_leader),
    'race_result': callout('%RACE_RESULT_CALL%', when_no_result),
    'lineup': unless_practice(checked_callout('The lineup is %LINEUP%', '%LINEUP%', NO_PILOTS),
                              PRACTICE_MODE),
    'freqs': unless_practice(checked_callout('Frequencies. %FREQS%', '%FREQS%', NO_PILOTS),
                             PRACTICE_MODE),
    'lap_totals': callout('%COOP_RACE_LAP_TOTALS%', 'there are no lap totals'),
    'coop_info': callout('%COOP_RACE_INFO%', 'this is not a co-op race'),
    'race_time': callout('%RACE_TIME_CALL%', NO_RACE),
    'race_status': callout('%RACE_STATUS_CALL%', NO_RACE),
    'callout': cmd_callout,
    'fastest_lap': callout('%FASTEST_RACE_LAP_CALL%', NO_RACE_DATA),
    'fastest_speed': callout('%FASTEST_RACE_SPEED_CALL%', NO_RACE_DATA),
    'event_fastest_lap': callout('%FASTEST_EVENT_LAP_CALL%', NO_EVENT_DATA),
    'event_fastest_speed': callout('%FASTEST_EVENT_SPEED_CALL%', NO_EVENT_DATA),
    # %HEAT% is a bare name, unlike the _CALL tokens above
    # with no heat selected the server fills %HEAT% with the word "None"
    'heat': unless_practice(checked_callout('The current heat is %HEAT%', '%HEAT%', NO_HEAT,
                                            ('None',)), PRACTICE_MODE),
    # these name a pilot, and so carry a pilot id out with the callout
    'pilot_fastest_lap': pilot_callout('%FASTEST_LAP%'),
    'pilot_fastest_speed': pilot_callout('%FASTEST_SPEED%'),
    # the pilot's best of the event; the server resolves these by pilot rather
    # than by seat, so they answer for a pilot not in the current heat too
    'pilot_event_fastest_lap': pilot_callout('%FASTEST_EVENT_LAP_PILOT_CALL%',
                                             when_no_event_pilot_data),
    'pilot_event_fastest_speed': pilot_callout('%FASTEST_EVENT_SPEED_PILOT_CALL%',
                                               when_no_event_pilot_data),
    'pilot_lap_count': pilot_callout('%LAP_COUNT_CALL%'),
    # the one command that fetches its value instead of sending a callout, so
    # that it can word the answer as a lap number
    'pilot_lap_number': cmd_pilot_lap_number,
    'pilot_position': pilot_callout('%POSITION_CALL%'),
    # empty here is the answer, not the absence of one: the time-behind tokens
    # are empty for whoever is in front
    'pilot_time_behind': pilot_callout('%TIME_BEHIND_CALL%', 'leading'),
    'pilot_last_lap': pilot_callout('%LAST_LAP%'),
    'pilot_last_speed': pilot_callout('%LAST_SPEED%'),
    'pilot_average_lap': pilot_callout('%AVERAGE_LAP%'),
    # the whole event, resolved by pilot rather than by seat on the server;
    # "0 races" is a real answer, so the fallback only ever fires for a pilot
    # the server does not know
    'pilot_races_won': pilot_callout('%RACES_WON_PILOT_CALL%'),
    # the whole event, by pilot, including the race in progress until it is
    # saved; "0 laps" is a real answer, so the fallback only fires for a pilot
    # the server does not know
    'pilot_event_laps': pilot_callout('%LAPS_EVENT_PILOT_CALL%'),
    'meaning_of_life': cmd_meaning_of_life,
    'time': callout('The time is %CURRENT_TIME_AP%'),
    # these change the race rather than describe it, and are dropped from both
    # the matcher and the grammar unless --race-management-enabled is given
    'start_race': cmd_start_race,
    'stop_race': cmd_stop_race,
    'save_race': cmd_save_race,
    'delete_last_lap': pilot_lap_action(DELETE_EVENT, DELETED, confirm=CONFIRM_DELETE),
    'restore_last_lap': pilot_lap_action(RESTORE_EVENT, RESTORED),
    'undo_delete': cmd_undo_delete,
    'recover_lap': pilot_auto_adjust(AUTO_ADJUST_EVENT),
    'undo_recover': pilot_auto_adjust(UNDO_AUTO_ADJUST_EVENT),
    'undo_recover_last': cmd_undo_recover_last,
}


def set_aside(path):
    '''Rename an existing file to <stem>_old<n><ext>, the lowest n not yet taken.

    For the profile an enrolment is about to replace. A voice profile cannot be
    recreated except by enrolling again, so the old one is kept rather than
    overwritten -- one was lost that way once, and it was a day's field
    session to get back.
    '''
    if not os.path.exists(path):
        return None
    stem, ext = os.path.splitext(path)
    n = 1
    while os.path.exists('{}_old{}{}'.format(stem, n, ext)):
        n += 1
    kept = '{}_old{}{}'.format(stem, n, ext)
    os.rename(path, kept)
    return kept


def enroll(listener, beeper, log, args):
    """Record the operator's voice from a handful of wake phrases.

    Each one has to be a real wake -- the phrase and a command, as they will
    be said in use -- so the vectors describe the voice saying what it will
    actually say. Done wherever the assistant will run, because the vectors
    carry the microphone and the surroundings as much as the voice; a profile
    made indoors will not match the field.
    """
    print('')
    print('Enrolling. Say "hey rotor hazard" and a command, {} times; a tone answers '
          'each one. Ctrl+C keeps what has been said so far.'.format(ENROLL_COUNT))
    vectors, frames = [], []
    beeper.play('ready')
    try:
        for found in listener.listen(seconds=args.seconds):
            spk = found.result.get('spk')
            if found.tag != TAG_WAKE or not spk:
                continue
            vectors.append(spk)
            frames.append(found.result.get('spk_frames', 0))
            beeper.play('ok')
            print('  {:2}/{}  {!r}  ({} frames)'.format(
                len(vectors), ENROLL_COUNT, found.text, frames[-1]))
            log.write('ENROLL', "{} text='{}' frames={}".format(
                len(vectors), found.text, frames[-1]), echo=False)
            if len(vectors) >= ENROLL_COUNT:
                break
    except KeyboardInterrupt:
        print('')
    if len(vectors) < 3:
        print('Only {} wake phrases heard; nothing written. Three is the least worth '
              'keeping.'.format(len(vectors)))
        log.close()
        return 1
    profile = {'created': datetime.now().isoformat(timespec='seconds'),
               'device': listener.device_name, 'assistant': VERSION,
               'frames': frames, 'vectors': vectors}
    kept = set_aside(args.speaker_file)
    if kept:
        print('Previous profile kept as {}'.format(os.path.basename(kept)))
        log.write('ENROLL', 'previous profile kept as {}'.format(kept), echo=False)
    with open(args.speaker_file, 'w', encoding='utf-8') as fh:
        json.dump(profile, fh)
    beeper.play('ready')
    print('Wrote {} vectors to {}'.format(len(vectors), args.speaker_file))
    log.write('ENROLL', 'wrote {} vectors to {}'.format(len(vectors), args.speaker_file),
              echo=False)
    log.close()
    return 0


def strip_wake(text, phrase=WAKE_PHRASE):
    '''Return the words after the phrase, with any repeat of it removed.

    Words before it are dropped. Text without the phrase comes back whole.
    '''
    pattern = r'\b' + re.escape(phrase) + r'\b'
    parts = re.split(pattern, text, maxsplit=1)
    rest = re.sub(pattern, ' ', parts[1]) if len(parts) > 1 else text
    return ' '.join(rest.split())


def main():
    # --config is read before the real parser is built, because its contents
    # become that parser's defaults
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument('--config', default=None)
    pre_args, _ = pre.parse_known_args()

    ap = argparse.ArgumentParser(
        description='RotorHazard voice assistant v{}.'.format(VERSION))
    ap.add_argument('--version', action='version', version='assistant {}'.format(VERSION))
    add_listener_args(ap)
    ap.add_argument('--server', default=DEFAULT_SERVER,
                    help='RotorHazard base URL (default %(default)s)')
    ap.add_argument('--duck', type=float, default=None,
                    help='seconds to mute the mic after replying (default: from reply length)')
    ap.add_argument('--timeout', type=float, default=5.0,
                    help='seconds to wait for the server echo (default %(default)s)')
    ap.add_argument('--reprompt', action='store_true',
                    help='have the server say "{}" when a command is not recognized; by '
                         'default the fail tone alone is the answer'.format(NOT_UNDERSTOOD))
    ap.add_argument('--no-tones', action='store_true',
                    help='do not play the local feedback tones')
    ap.add_argument('--tone-volume', type=float, default=tones.DEFAULT_VOLUME,
                    help='feedback tone volume, 0 to 1 (default %(default)s)')
    ap.add_argument('--speech-volume', type=float, default=None,
                    help='level for the spoken confirmation, 0 to 1 (default: {:.0f} dB '
                         'below --tone-volume)'.format(tones.SPEECH_HEADROOM_DB)),
    ap.add_argument('--speaker-threshold', type=float, default=None, metavar='0..1',
                    help='refuse a wake phrase whose voice scores below this against the '
                         'enrolled profile (default: off, scores are only logged). Set it '
                         'from the scores in a real session\'s log, not by guessing')
    ap.add_argument('--name-only-threshold', type=float, default=NAME_ONLY_THRESHOLD,
                    metavar='0..1',
                    help='take "rotor hazard" and a matching command, without the "hey", as '
                         'a wake when the voice scores at least this against the enrolled '
                         'profile (default %(default)s; null in the config file turns it off)')
    ap.add_argument('--speech-rate', type=int, default=CONFIRM_RATE, metavar='-10..10',
                    help='how fast the spoken confirmation is said, 0 being the speech '
                         "engine's normal pace (default %(default)s)"),
    ap.add_argument('--tone-test', action='store_true',
                    help='play each feedback tone and exit, for setting the volume')
    ap.add_argument('--reply-gap', type=float, default=REPLY_GAP_SEC,
                    help='pause between the tone and the reply, seconds '
                         '(default %(default)s)')
    ap.add_argument('--follow-up', type=float, default=FOLLOW_UP_SEC,
                    help='seconds to start saying a command after the wake phrase alone, '
                         'after a held start of one, or after a fail tone; one already '
                         'being said then is waited for (default %(default)s)')
    ap.add_argument('--race-management-enabled', type=config.truth, nargs='?', const=True,
                    default=False, metavar='true|false',
                    help='allow starting, stopping and saving the race by voice '
                         '(default %(default)s). Off unless asked for: these change the '
                         'race. With the flag off they are recognized and refused with '
                         'the reason')
    ap.add_argument('--race-modification-enabled', type=config.truth, nargs='?', const=True,
                    default=False, metavar='true|false',
                    help="allow deleting and restoring a pilot's last lap by voice "
                         '(default %(default)s); gated separately from race management, '
                         'and deleting asks for confirmation')
    ap.add_argument('--commands', default=COMMANDS_FILE,
                    help='command-definitions file (default: %(default)s)')
    ap.add_argument('--log', default=None,
                    help='log file path (default: logs/assistant_<timestamp>.log)')
    ap.add_argument('--speaker-file', default=SPEAKER_FILE, metavar='PATH',
                    help='the voice profile to read, or to write with --enroll '
                         '(default: %(default)s). A test can point this somewhere '
                         'harmless instead of touching the real profile')
    ap.add_argument('--no-speaker', action='store_true',
                    help='ignore {} for this run: no voice scoring and no refusals, '
                         'as if no profile existed. For feeding the assistant speech '
                         'that is not the operator\'s, as the voice simulator does'.format(
                             os.path.basename(SPEAKER_FILE)))
    ap.add_argument('--enroll', action='store_true',
                    help='record the operator\'s voice: listen for {} wake phrases, write '
                         'their speaker vectors to {} and exit. Do it on the microphone '
                         'and in the place the assistant will be used'.format(
                             ENROLL_COUNT, os.path.basename(SPEAKER_FILE)))
    ap.add_argument('--sim', action='store_true',
                    help='run without a timer: everything behaves as usual but nothing '
                         'is sent, and replies are printed instead of spoken')
    ap.add_argument('--config', default=None,
                    help='JSON config file (default: {} beside this program, '
                         'used only if present)'.format(config.DEFAULT_NAME))
    config_path = pre_args.config or os.path.join(HERE, config.DEFAULT_NAME)
    try:
        settings, auth, config_warnings = config.load(
            config_path, ap, explicit=pre_args.config is not None)
    except (OSError, ValueError) as ex:
        print('Could not read config: {}'.format(ex))
        return 2
    ap.set_defaults(**settings)
    args = ap.parse_args()
    for warning in config_warnings:
        print('warning: {}'.format(warning))

    if args.list_devices:
        list_devices()
        return 0

    beeper = tones.Tones(volume=args.tone_volume, enabled=not args.no_tones,
                         speech_volume=args.speech_volume)
    # Rendered once, because it is always the same sentence and rendering it
    # costs a whole speech-engine process. Failing is not fatal: the prompt then
    # goes out to the server like any other reply, which is slower and less
    # certain but still asks the question.
    confirm_clips = {}
    if args.race_management_enabled and not args.no_tones:
        try:
            confirm_clips[CONFIRM_STOP] = synth_speech(
                CONFIRM_STOP, lead_sec=0.05, tail_sec=0.15,
                rate=args.speech_rate, voice=CONFIRM_VOICE)
        except Exception as ex:
            print('warning: could not render the confirmation prompt ({}); it will be '
                  'spoken by the timer instead'.format(ex))
    if args.tone_test:
        for name in ('wake', 'ok', 'fail', 'ready'):
            print('  {}'.format(name))
            time.sleep(beeper.play(name) + 0.4)
        return 0

    # dropped from the handlers as well as from the file, so neither half is
    # reported as missing its other half
    handlers = dict(HANDLERS)
    enabled = set()
    if args.race_management_enabled:
        enabled.update(RACE_COMMANDS)
    if args.race_modification_enabled:
        enabled.update(MODIFY_COMMANDS)
    # a guarded command whose flag is off keeps its phrasings and answers with
    # the reason, rather than disappearing
    for name in RACE_COMMANDS:
        if name not in enabled:
            handlers[name] = disabled('race_management_enabled')
    for name in MODIFY_COMMANDS:
        if name not in enabled:
            handlers[name] = disabled('race_modification_enabled')
    # the confirmation word is in the grammar whenever anything can ask for it
    extra_vocab = (CONFIRM_WORD,) if enabled else ()
    try:
        commands, warnings = build_command_set(
            args.commands, handlers, contiguous=CONTIGUOUS_COMMANDS,
            misheard=MODIFY_COMMANDS)
    except (OSError, ValueError) as ex:
        print('Could not read commands file: {}'.format(ex))
        return 2
    for warning in warnings:
        print('warning: {}'.format(warning))
    if not commands.commands:
        print('No usable commands in {}'.format(args.commands))
        return 2
    # "for" is always in the grammar and always filler: it has to be heard for
    # missed_pilot to see a name was lost, and not only with four callouts
    commands.set_slot('count', number_words(COUNT_NUMBERS_MIN))
    start_decoys = tuple(sorted(set(decoy_words(COUNT_NUMBERS_MIN)) | {DANGLING_WORD}))
    commands.set_fillers(start_decoys)
    vocab = base_vocab = commands.vocabulary(tuple(extra_vocab) + start_decoys)

    model_path = find_model(args.model, MODELS_DIR)
    say_samples = build_say_samples(args) if args.say else None
    os.makedirs(LOGS_DIR, exist_ok=True)
    log_path = args.log or os.path.join(
        LOGS_DIR, 'assistant_{}.log'.format(datetime.now().strftime('%Y%m%d_%H%M%S')))
    log = Logger(log_path)

    # one lookup for the whole session, so no connection pays the cost of an
    # IPv6 candidate the server is not listening on
    server_url, resolve_note = resolve_ipv4(normalize_url(args.server))
    if resolve_note:
        log.write('RESOLVE', resolve_note, echo=False)

    # enrolling needs the microphone and the model and nothing else
    if args.enroll:
        args.sim = True
    creds = config.credentials(auth, server_url)
    client = (SimClient(server_url) if args.sim
              else Client(server_url, verbose=False, auth=creds))
    try:
        client.connect()
    except Exception as ex:
        print('Could not connect to {}: {}'.format(server_url, ex))
        print('Is the RotorHazard server running?')
        log.write('ERROR', 'connect failed: {}'.format(ex), echo=False)
        log.close()
        return 2

    if not client.speak(GREETING, args.timeout):
        if client.rejected_for_auth():
            print('')
            print('The timer refused the greeting: it requires admin credentials.')
            print('Check the "username" and "password" values in the '
                  "'config.json' file.")
            log.write('ERROR', 'greeting refused: authentication required', echo=False)
            client.disconnect()
            log.close()
            return 2
        # no echo at all is not an auth problem and not necessarily fatal, so it
        # is reported and the run continues
        print('warning: the timer did not echo the greeting; replies may not be heard')
        log.write('WARN', 'greeting not echoed', echo=False)
    else:
        log.write('GREET', GREETING, echo=False)

    print('Loading model: {}'.format(os.path.basename(model_path)))
    # the speaker model is attached only when there is something to do with
    # its vectors: a profile to score against, or an enrolment to write one
    speaker_vectors = None if args.no_speaker else load_speaker(args.speaker_file)
    if args.no_speaker and os.path.exists(args.speaker_file):
        log.write('SPEAKER', 'profile ignored (--no-speaker)', echo=False)
    spk_model_path = os.path.join(MODELS_DIR, SPEAKER_MODEL)
    if (speaker_vectors or args.enroll) and not os.path.isdir(spk_model_path):
        print('warning: {} is missing; run "python get_model.py speaker". Voice scoring '
              'is off.'.format(spk_model_path))
        log.write('WARN', 'speaker model missing', echo=False)
        speaker_vectors = None
        if args.enroll:
            log.close()
            return 2
    if not (speaker_vectors or args.enroll):
        spk_model_path = None
    started = time.monotonic()
    stats = {'wake': 0, 'ran': 0, 'unmatched': 0, 'other_voice': 0, 'name_voiced': 0}
    armed_until = [0.0]
    # the start of a command held for the rest of it, joined to the next utterance
    carry = [None]
    # until when, after a fail tone, a command is taken without the wake phrase
    retry_until = [0.0]
    # whether speech began inside the listening or the retry window: the window
    # is the time to start a command, so one still being said when it ends counts
    armed_spoke = [False]
    retry_spoke = [False]
    # a race-management command waiting to be confirmed: (name, Action, deadline).
    # Kept apart from armed_until because the confirmation word is one word, and
    # the follow-up window throws single words away so noise cannot burn it.
    pending = [None]
    was_muted = [False]
    # the browser's speak queue is held from the moment the wake phrase is heard
    # until there is something to say, so race commentary cannot talk over the
    # operator giving a command. pause_until is when to give up on a hold that
    # led nowhere -- a partial that was never a wake word, or a follow-up window
    # that expired unused.
    queue_paused = [False]
    pause_until = [0.0]
    level_window = []
    last_level_report = [started]

    def pause_queue(hold, refresh=False):
        """Hold the browser's speak queue for this long.

        The browser lets go of a hold by itself after five seconds, counted
        from when it was asked, and this side cannot change that. refresh asks
        again even when the queue is already held, restarting that clock: the
        hold taken at the wake word has expired by the time a confirmation has
        been asked and answered, and an action taken after that -- a deleted lap
        that changes the winner -- would otherwise land its announcements in a
        queue that is already running, ahead of the reply that explains them.
        """
        pause_until[0] = time.monotonic() + hold
        if not queue_paused[0] or refresh:
            # only count it as held if the request actually went, so a lost
            # connection does not leave a resume owing that can never be sent
            queue_paused[0] = client.pause_speaking()
            if queue_paused[0]:
                log.write('QUEUE', 'refreshed' if refresh else 'paused', echo=False)

    def resume_queue(why):
        if queue_paused[0]:
            queue_paused[0] = False
            pause_until[0] = 0.0
            log.write('QUEUE', 'resumed ({})'.format(why), echo=False)
            client.resume_speaking()

    def queue_resumed_by_reply():
        '''A priority callout carries resume_queue, so the browser has already
        lifted the hold and sending another resume would say nothing new.'''
        queue_paused[0] = False
        pause_until[0] = 0.0

    def on_connection_change(up):
        '''Follow the connection from the client's own background thread.

        A hold cannot outlive the connection that asked for it: the browser drops
        it after its own timeout and the resume could never be sent anyway, so
        the flag is cleared rather than left owing.
        '''
        log.write('LINK', 'connected' if up else 'lost', echo=False)
        if not up:
            queue_paused[0] = False
            pause_until[0] = 0.0
        elif state_loaded[0]:
            # whatever changed while the link was down -- the heat, Practice
            # Mode, the race, the callouts -- was broadcast to nobody here, so
            # ask again. Off this thread, which is the client's own.
            threading.Thread(target=load_state, daemon=True).start()

    client.on_connection_change = on_connection_change
    # set once the startup request has gone, so only a reconnect asks again
    state_loaded = [False]

    def load_state():
        client.emit('load_data', {'load_types': ['current_heat', 'race_status', 'callouts']})

    def on_tick(level, partial, gate_state, tick):
        # A heat's pilots land here rather than where they were worked out, so
        # the grammar is changed only by the thread that decodes with it, and
        # only in a genuine silence. Swapping it calls Reset, which throws away
        # the utterance in progress: an empty partial is not enough on its own,
        # because it is also empty for the first blocks of speech, before Vosk
        # has decoded anything. That cost a spoken pilot name -- the swap landed
        # a millisecond before the phrase finalized and only its tail survived.
        # Waiting for the level to sit at the floor, and for any follow-up window
        # to be over, means the worst case is that the new heat's names arrive a
        # moment later than they could have.
        if (not partial and listener.quiet_blocks >= QUIET_TO_SWAP_BLOCKS
                and time.monotonic() >= armed_until[0]):
            update = take_pilots()
            if update:
                apply_pilots(update)
            # the callout numbers go into the grammar under the same guard,
            # for the same reason
            apply_numbers()
        level_window.append(level)
        # the earliest the wake phrase can be acted on. The partial is not
        # trustworthy enough to answer from -- it speculatively completes a
        # grammar phrase before the audio supports it -- but it is good enough to
        # stop the browser talking, because being wrong costs only a short
        # silence that the next few lines undo.
        # the reply being decoded is not the operator answering a window
        if partial and not listener.muted:
            if time.monotonic() < armed_until[0]:
                armed_spoke[0] = True
            if time.monotonic() < retry_until[0]:
                retry_spoke[0] = True
        if partial and WAKE_PHRASE in partial:
            pause_queue(PAUSE_HOLD_SEC)
        if pending[0] and time.monotonic() > pending[0][2] and not (
                (partial or listener.quiet_blocks < QUIET_TO_SWAP_BLOCKS)
                and time.monotonic() < pending[0][2] + CONFIRM_GRACE_SEC):
            # a confirmation nobody answered, or one still being spoken when the
            # grace ran out. Sounded rather than left silent, because saying
            # nothing here looks exactly like a race that has been stopped
            name = pending[0][0]
            pending[0] = None
            beep('fail')
            resume_queue('confirmation expired')
            log.write('CONFIRM', '{} not confirmed, cancelled'.format(name), echo=False)
            print(ERASE + C_DIM + 'not confirmed; {} cancelled'.format(name) + C_OFF)
        if carry[0] and time.monotonic() > armed_until[0] and not partial and not armed_spoke[0]:
            # held for the rest of a command that never came; not while speech that
            # began in the window is still to be handed over, since it is the rest
            held = carry[0]
            carry[0] = None
            stats['unmatched'] += 1
            beep('fail')
            resume_queue('nothing understood')
            log.write('NOMATCH', "reason=nothing followed text='{}'".format(held), echo=False)
            print(ERASE + C_DIM + 'no command in {!r}'.format(held) + C_OFF)
            open_retry()
        if (queue_paused[0] and pause_until[0] and time.monotonic() > pause_until[0]
                and not partial and not armed_spoke[0]):
            resume_queue('nothing came of it')
        # the mute lifts partway through a block, and only this hook sees every
        # block; announcing the exact moment saves anyone downstream -- a person
        # or voice_sim.py -- from estimating it from the reply's length
        if was_muted[0] and not listener.muted:
            log.write('READY', 'microphone live again', echo=False)
            print(ERASE + C_DIM + 'mic ready' + C_OFF)
        was_muted[0] = listener.muted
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
            gate_at = listener.gate_threshold
            log.write('LEVEL', 'avg={:.1f} peak={:.1f} min={:.1f} noise_floor={:.1f} '
                      'endpoint_at={:.1f} gate_at={} dBFS over {}s'.format(
                          sum(level_window) / len(level_window), max(level_window),
                          min(level_window), listener.noise_floor,
                          listener.endpoint_threshold,
                          'off' if gate_at is None else '{:.1f}'.format(gate_at),
                          LEVEL_REPORT_SEC), echo=False)
            level_window.clear()
            last_level_report[0] = now

    def open_retry():
        '''Take a command without the wake phrase for a while after a fail tone.'''
        retry_until[0] = time.monotonic() + args.follow_up

    def name_bar():
        '''The score the name without "hey" needs: never below the wake threshold.'''
        return max(args.name_only_threshold, args.speaker_threshold or 0.0)

    def voiced_name(found):
        '''Return found as a wake if it is the operator's voice saying the name
        alone, or the name and a command, with at most NAME_LEAD_WORDS_MAX words
        before it.'''
        rest = strip_wake(found.text, NAME_PHRASE)
        if rest == found.text or (rest and commands.match(rest)[0] is None):
            return found
        lead = [w for w in found.text.split(NAME_PHRASE, 1)[0].split() if w != '[unk]']
        if len(lead) > NAME_LEAD_WORDS_MAX:
            return found
        score = speaker_score(speaker_vectors, found.result.get('spk'))
        if score is None or score < name_bar():
            return found
        stats['name_voiced'] += 1
        log.write(TAG_NAME_VOICED, "score={:.3f} at least {:.2f} text='{}'".format(
            score, name_bar(), found.text), echo=False)
        return found._replace(tag=TAG_WAKE, text='{} {}'.format(WAKE_PHRASE, rest).strip(),
                              promoted=NAME_VOICED_NOTE)

    def missed_pilot(text):
        '''Whether text ends on DANGLING_WORD, or on it and DANGLING_TAIL words,
        where a pilot's name would make it a pilot command, so a name was said
        and not heard.'''
        words = [w for w in text.split() if w != '[unk]']
        pilots = commands.slot_values.get('pilot') or []
        cut = len(words)
        while cut and words[cut - 1] in DANGLING_TAIL:
            cut -= 1
        if not cut or words[cut - 1] != DANGLING_WORD or not pilots:
            return False
        command, slots = commands.match(' '.join(words[:cut] + [pilots[0]] + words[cut:]))
        return command is not None and 'pilot' in slots

    def utterance_complete(partial):
        '''Whether what has been heard so far already forms a whole utterance.

        Asked only to decide how long to keep waiting for more speech, never for
        the answer, so a speculative partial cannot produce a wrong result -- at
        worst it restores the timing this replaced. The wake phrase on its own
        counts, because that is a complete thing to say and its tone should not
        be kept waiting.
        '''
        rest = strip_wake(partial)
        if not rest:
            return True
        # a command that more words could turn into a different one is not
        # finished: "fastest speed today" before "for david" was cut off by a
        # pause and answered for the whole event
        return commands.match(rest)[0] is not None and not commands.could_extend(rest)

    listener = WakeListener(
        model_path, device=args.device, rate=args.rate, gate=None if args.no_gate else args.gate,
        min_word_ms=args.min_word_ms,
        gate_margin_db=None if args.no_gate else args.gate_margin,
        endpoint_margin_db=args.endpoint_margin, extra_vocab=vocab,
        is_complete=utterance_complete, spk_model_path=spk_model_path,
        on_reject=lambda via, why: log.write('REJECT', 'via={:<7} {}'.format(via, why), echo=False),
        on_tick=on_tick,
        on_audio_status=lambda s: log.write('AUDIO', 'stream status: {}'.format(s)))

    ctx = {'server': server_url, 'client': client, 'log': log, 'args': args,
           'auth': creds, 'pilot_forms': {}}

    lexicon = load_lexicon(model_path)
    heat_state = [None]
    ready_pilots = queue.Queue()

    def derive_pilots(heat_id, wanted):
        '''Work out how the heat's pilots can be said, off the listening thread.

        Runs on its own thread because it synthesizes and decodes every name,
        which takes seconds: doing it where the event arrives would block the
        client, and doing it in the listening loop would delay the answer to
        whatever is said next. The result is handed back rather than applied, so
        the grammar is only ever touched by the thread that owns the recognizer.
        '''
        def work():
            try:
                pilots = fetch_pilots(ctx, wanted)
                claims = {}
                if pilots:
                    claims, clips = derive(pilots, listener.model, lexicon)
                    # whole forms, not their words, for the reason in
                    # CommandSet.vocabulary: a split name puts its fragments in
                    # the grammar as words noise can land on
                    vocab = sorted(set(base_vocab) | set(claims))
                    # hear each name again now the grammar it competes in exists
                    refine(pilots, claims, clips, listener.model, vocab, WAKE_PHRASE)
                # The delete prompt names the pilot, so there is one per pilot
                # and they are rendered here, with the heat, where the cost of
                # a speech-engine process is already being paid off the
                # listening thread. One that fails to render is asked through
                # the server instead, like any other prompt without a clip.
                prompts = {}
                if pilots and args.race_modification_enabled and not args.no_tones:
                    texts = [CONFIRM_DELETE.format(p['spoken']) for p in pilots]
                    for text, clip in zip(texts, synth_many(
                            texts, lead_sec=0.05, tail_sec=0.15, rate=args.speech_rate,
                            voice=CONFIRM_VOICE)):
                        if clip is not None:
                            prompts[text] = clip
                ready_pilots.put((heat_id, pilots, claims, prompts))
            except Exception as ex:
                log.write('ERROR', 'could not read the heat: {}'.format(ex), echo=False)

        threading.Thread(target=work, daemon=True).start()

    def take_pilots(timeout=None):
        '''The next finished derivation, or None.'''
        try:
            return ready_pilots.get(timeout=timeout) if timeout else ready_pilots.get_nowait()
        except queue.Empty:
            return None

    def apply_pilots(update):
        '''Take a finished derivation into the grammar.'''
        heat_id, pilots, claims, prompts = update
        # the heat last raced keeps its names until the next race, for marshaling
        # its saved run after the save has moved the timer on to the next heat
        commands.set_slot('pilot', sorted(set(claims) | set(ctx.get('raced_forms') or {})))
        listener.set_vocabulary(grammar_vocab())
        ctx['pilot_forms'] = dict(claims)
        ctx['pilot_spoken'] = {p['id']: p['spoken'] for p in pilots}
        # the previous heat's prompts go with its names; the stop prompt stays
        stop_clip = confirm_clips.get(CONFIRM_STOP)
        confirm_clips.clear()
        if stop_clip is not None:
            confirm_clips[CONFIRM_STOP] = stop_clip
        confirm_clips.update(prompts)
        log.write('PILOTS', 'heat={} {}'.format(
            heat_id, [p['callsign'] for p in pilots]), echo=False)
        print(ERASE + C_DIM + 'heat {}: {}'.format(
            heat_id, ', '.join(p['callsign'] for p in pilots) or 'no pilots') + C_OFF)

    # the callout list as last received, and the number words it calls for,
    # waiting to be put in the grammar by the listening thread in a silence
    pending_numbers = [None]
    # set once any callout list has arrived, so startup can wait for the first
    callouts_seen = threading.Event()
    # set by each 'callouts' that arrives, for refresh_callouts to wait on
    callouts_arrived = threading.Event()

    def refresh_callouts():
        '''Ask for the callout list and wait briefly for it; the old copy stands
        if none comes, as it does when every callout has been deleted.'''
        callouts_arrived.clear()
        client.emit('load_data', {'load_types': ['callouts']})
        if not callouts_arrived.wait(CALLOUT_FRESH_WAIT_SEC):
            log.write('CALLOUTS', 'no fresh list within {}s, using the last'.format(
                CALLOUT_FRESH_WAIT_SEC), echo=False)

    if not args.sim:
        ctx['refresh_callouts'] = refresh_callouts

    # decoys for the numbers now in the grammar; every grammar rebuild, for a
    # new heat as much as a new callout list, has to carry them
    decoys = [start_decoys]

    def grammar_vocab():
        return commands.vocabulary(tuple(extra_vocab) + tuple(decoys[0]))

    def apply_numbers():
        '''Put the pending callout numbers in the grammar. Only from the thread
        that decodes with it, and only when nothing is being decoded.'''
        count = pending_numbers[0]
        if count is None:
            return
        pending_numbers[0] = None
        commands.set_slot('number', number_words(count))
        counted = max(count, COUNT_NUMBERS_MIN)
        commands.set_slot('count', number_words(counted))
        decoys[0] = tuple(sorted(set(decoy_words(counted)) | {DANGLING_WORD}))
        commands.set_fillers(decoys[0])
        listener.set_vocabulary(grammar_vocab())
        print(ERASE + C_DIM + 'callouts: {}'.format(count) + C_OFF)

    def on_server_event(event, payload):
        '''Watch the heat change, from the client's own thread.

        'current_heat' rather than 'race_status' because it is emitted first on a
        heat change and carries the seats, so the pilots are known without asking
        for them.
        '''
        if event == 'callouts' and isinstance(payload, list):
            # The Run page's numbered callouts, asked for at startup, at each
            # staging and each time one is played. The page saves them as a plain list with the blanks
            # dropped, which is what makes callout N simply the Nth entry. Only
            # a change reaches the grammar, since putting it there costs a
            # recognizer reset.
            texts = [str(t) for t in payload]
            if texts != ctx.get('callouts'):
                ctx['callouts'] = texts
                pending_numbers[0] = len(texts)
                log.write('CALLOUTS', '{} defined'.format(len(texts)), echo=False)
            callouts_seen.set()
            callouts_arrived.set()
            return
        if event == 'race_status' and isinstance(payload, dict):
            status = payload.get('race_status')
            if status == RACE_STAGING and ctx.get('race_status') != RACE_STAGING:
                # a race is about to run: pick up any callouts edited since the
                # last one. The reply comes back on 'callouts', above.
                client.emit('load_data', {'load_types': ['callouts']})
            # only the two messages that describe the race rather than missing
            # data need this, but it is a broadcast either way
            if status == RACE_RACING and ctx.get('race_status') != RACE_RACING:
                # the heat now racing is the one whose saved run a marshal
                # command means once this race is saved
                ctx['raced_forms'] = dict(ctx.get('pilot_forms') or {})
                ctx['raced_spoken'] = dict(ctx.get('pilot_spoken') or {})
            ctx['race_status'] = status
            # Taken from the race's own win status rather than from whether the
            # announcement asked for a winner tone. Those are not the same thing:
            # a co-op race that has met its benchmark is declared won and
            # deliberately suppresses the tone, so reading the tone flag made the
            # assistant ask whether to stop a race that was already over.
            #
            # Read fresh from every broadcast rather than remembered, because the
            # server sends one whenever the status changes -- including back to
            # none when the lap that won it is deleted.
            ctx['winner_declared'] = payload.get('win_status') == WIN_DECLARED
            return
        if event != 'current_heat' or not isinstance(payload, dict):
            return
        # the seats as well as the number: a pilot added to the heat already
        # selected comes as a broadcast for the same heat, and was missed
        heat_id = payload.get('current_heat')
        # kept for the commands: no heat named is Practice Mode
        ctx['heat_id'] = heat_id
        ctx['heat_known'] = True
        seats = seated_pilot_ids(payload)
        if (heat_id, seats) == heat_state[0]:
            return
        heat_state[0] = (heat_id, seats)
        derive_pilots(heat_id, seats)

    client.on_event = on_server_event

    log.write('START', "assistant={} server='{}' device='{}' commands={} vocab={}".format(
        VERSION, server_url, listener.device_name,
        [c.name for c in commands.commands], ' '.join(vocab)), echo=False)
    # every setting in force, whatever it came from -- the command line, the
    # config file or a default -- so a log from the field says what it ran with.
    # The credentials are deliberately not among them: the file holds a real
    # password, and the log travels.
    settings = ' '.join('{}={!r}'.format(k, v) for k, v in sorted(vars(args).items()))
    log.write('CONFIG', "file='{}' auth={} {}".format(
        config_path if os.path.exists(config_path) else '(none)',
        'yes' if creds else 'no', settings), echo=False)
    print('Assistant: v{}'.format(VERSION))
    print('Device:    {}'.format(listener.device_name))
    if speaker_vectors:
        gate = ('wakes below {:.2f} refused'.format(args.speaker_threshold)
                if args.speaker_threshold is not None else 'scores logged, nothing enforced')
        if args.name_only_threshold is not None:
            gate += '; name and command without "hey" taken at {:.2f} or above'.format(
                name_bar())
        print('Speaker:   {} enrolled vectors in {}; {}'.format(
            len(speaker_vectors), os.path.basename(args.speaker_file), gate))
        log.write('SPEAKER', '{} vectors from {}; {}'.format(
            len(speaker_vectors), args.speaker_file, gate), echo=False)
    print('Server:    {}'.format(
        'simulation, nothing is sent' if args.sim else
        args.server if server_url == args.server
        else '{} -> {}'.format(args.server, server_url)))
    print('Commands:  {} (from {})'.format(
        ', '.join(c.name for c in commands.commands), os.path.basename(args.commands)))
    print('Tones:     {}'.format(
        'off' if args.no_tones else 'on at {:.2f}'.format(args.tone_volume)))
    print('Config:    {}'.format(
        config_path if os.path.exists(config_path) else '(none)'))
    print('Auth:      {}'.format(
        'not used in simulation' if args.sim
        else 'as ' + creds[0] if creds else 'none'))
    print('Log:       {}'.format(log_path))
    if args.sim:
        print('\nSimulation: replies are printed here, and tokens are not expanded.')
    else:
        try:
            timer_version = fetch_server_version(server_url, creds)
        except Exception as ex:
            timer_version = None
            log.write('ERROR', 'version fetch failed: {}'.format(ex), echo=False)
        print('Timer:     {}'.format('v' + timer_version if timer_version else 'version unknown'))
        log.write('SERVER', 'version={} required={}'.format(
            timer_version, MIN_SERVER_VERSION), echo=False)
        version_warning = server_version_warning(timer_version)
        if version_warning:
            print('\n' + C_NAME + 'WARNING: {}'.format(version_warning) + C_OFF + '\n')
            log.write('WARN', version_warning, echo=False)
    if say_samples is not None:
        print('Injecting: {!r}\n'.format(args.say))
    else:
        print('Say "Hey RotorHazard, what version are you running". Ctrl+C to stop.\n')

    tone_until = [0.0]

    def beep(name):
        '''Play a feedback tone. The mic is deliberately left open.

        Muting here would clip the start of whatever is said next, and measurement
        says it buys nothing: fed through this recognizer, every tone at -20 to
        -40 dBFS produced no word at all, and a command spoken with a tone mixed
        over its first 90 ms still came through intact. A pure sine has no formant
        structure to fit a phone to, and the fades remove the broadband click that
        would have been the real hazard. Do not re-add muting without re-measuring.
        '''
        # the clock starts when play() returns, not before it: opening the
        # output stream takes about 40 ms, and reading the time first would
        # spend that out of the tone's own budget
        wait = beeper.play(name)
        tone_until[0] = time.monotonic() + wait

    def respond(phrase, pilot_id=None, if_empty=None):
        '''Say one thing, and say something else if it turns out to say nothing.

        Returns the seconds the microphone is muted for, so a caller that
        expects an answer knows when the operator can first be heard.

        The server expands a callout that has no data to an empty string, which
        the browser speaks as silence. A question answered with silence is
        indistinguishable from one that was not heard, so an empty echo is
        followed by whatever the command said to fall back to.
        '''
        duck = args.duck if args.duck is not None else duck_seconds(phrase)
        listener.mute(duck)
        # let the acknowledgement tone finish being heard before the reply
        # starts. tone_until already allows for output latency, which is the part
        # that matters: queueing the tone is not playing it, and the reply used to
        # begin before the tone had become audible at all.
        remaining = tone_until[0] + args.reply_gap - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        sent = time.monotonic()
        ok = client.speak(phrase, args.timeout,
                          {'pilot_id': pilot_id} if pilot_id else None)
        # the server expands tokens like %RACE_FORMAT%, so the echo is the text
        # that will actually be spoken and the only sound basis for how long to
        # stay muted; a token counts as one word but may speak as several
        echo = client.last_echo
        spoken = echo or phrase
        if echo and '%' in echo:
            # doReplace leaves a token it cannot fill in place, and the browser
            # then reads it out; say so in the log rather than leaving the
            # operator wondering what it just said. Tested against the echo
            # rather than against 'spoken', which falls back to the text that was
            # sent and so is full of tokens whenever the echo came back empty.
            log.write('TOKEN', "unfilled token in '{}'".format(echo), echo=False)
        muted = args.duck if args.duck is not None else duck_seconds(spoken)
        listener.mute(muted)
        armed_until[0] = 0.0
        elapsed = (time.monotonic() - sent) * 1000.0
        log.write('SPEAK', "{:.0f}ms {} text='{}'{}".format(
            elapsed, 'ok' if ok else 'NO ECHO', phrase,
            '' if spoken == phrase else " spoken='{}'".format(spoken)))
        # an empty echo means the browser spoke nothing, whatever was sent
        print(ERASE + C_WAKE + 'said: {}'.format(
            spoken if not ok or echo is None or echo.strip() else '(nothing)') + C_OFF)
        queue_resumed_by_reply()
        if ok and if_empty is not None and not (echo or '').strip():
            # the mute above was taken from the token that was sent, which is one
            # word and far too short for the sentence about to be spoken, so the
            # fallback goes through respond() again and times itself
            message = if_empty(ctx) if callable(if_empty) else if_empty
            log.write('EMPTY', "'{}' said nothing, answering '{}'".format(phrase, message),
                      echo=False)
            return respond(message)
        # how long the microphone is deaf for, which is when anything said in
        # reply to this can first be heard
        return muted

    def run_action(name, action):
        """Carry out a race-management command and report as its result says.

        Most say nothing on success: the acknowledgement tone has already
        sounded, and the server has its own voice for staging, the race and
        the win. Releasing the queue is then the point -- it was held from the
        moment the wake phrase was heard, and what it is holding back is
        exactly the commentary the operator now wants. An edit the server
        reports back on is spoken instead, through respond(), which releases
        the queue itself.
        """
        # the hold from the wake word has usually lapsed by now, and what this
        # action makes the server announce must queue behind the reply about it
        pause_queue(args.timeout, refresh=True)
        result = action.run()
        if result is False:
            # could not be done: a save that never finished, a lap that was
            # not there to delete or restore
            log.write('ACTION', 'name={} REFUSED'.format(name), echo=False)
            beep('fail')
            print(ERASE + C_DIM + '{}: not done'.format(name) + C_OFF)
            resume_queue('{} refused'.format(name))
        elif isinstance(result, str):
            log.write('ACTION', 'name={} done: {}'.format(name, result), echo=False)
            respond(result)
        else:
            log.write('ACTION', 'name={} sent'.format(name), echo=False)
            print(ERASE + C_WAKE + 'did: {}'.format(name.replace('_', ' ')) + C_OFF)
            resume_queue('acted on {}'.format(name))

    if not args.sim:
        # nothing has been broadcast yet, so ask for the heat once to get started
        load_state()
        state_loaded[0] = True
        # and wait for it before listening. Nothing is being decoded yet, so
        # there is no utterance for the grammar swap to disturb, and the first
        # command then already knows the pilots.
        print('Reading the heat...')
        first = take_pilots(PILOT_LOAD_WAIT_SEC)
        if first:
            apply_pilots(first)
        else:
            print('warning: no heat within {:.0f}s; pilot names will arrive later'.format(
                PILOT_LOAD_WAIT_SEC))
            log.write('WARN', 'no heat before listening started', echo=False)
        # the callouts were asked for in the same breath, and their numbers
        # should be in the grammar before the ready tone promises it is
        if not callouts_seen.wait(CALLOUT_LOAD_WAIT_SEC):
            print('no callouts defined on the timer')
            log.write('CALLOUTS', 'none received before listening started', echo=False)
        apply_numbers()

    if args.enroll:
        return enroll(listener, beeper, log, args)

    # everything that had to happen before a command can be understood has
    # happened: the model is loaded, the heat's pilots and the callout numbers
    # are in the grammar, and the microphone is open. Said aloud because the
    # operator is looking at the sky rather than at this window.
    beep('ready')

    try:
        for found in listener.listen(seconds=args.seconds, wav=args.wav, port=args.audio_port,
                                     samples=say_samples, realtime=say_samples is not None):
            over_reply = found.result.get('muted')
            if over_reply and (found.tag != TAG_WAKE or pending[0]):
                # heard while a reply was playing: only the wake phrase is
                # the operator for certain, and not even that during a
                # confirmation, which has to be answered with the mic live
                log.write(TAG_MUTED, "{} via={:<7} text='{}'{}{}".format(
                    found.tag, found.via, found.text, speaker_note(speaker_vectors, found),
                    timing_note(found)), echo=False)
                continue
            log.write(found.tag, "via={:<7} text='{}'{}{}{}{}".format(
                found.via, found.text, ' ({})'.format(found.promoted) if found.promoted else '',
                speaker_note(speaker_vectors, found), timing_note(found),
                ' over reply' if over_reply else ''))
            if pending[0]:
                # Only the confirmation word entirely on its own commits, and it
                # is checked before anything else so that one word is enough.
                #
                # Anything else is ignored rather than taken as a refusal. It
                # used to cancel, on the reasoning that the safe outcome should
                # need no decision -- but the first thing the microphone hears
                # after the prompt is the prompt, spoken back by the browser, and
                # that cancelled every confirmation before the operator had
                # finished hearing what they were being asked. Ignoring is just
                # as safe: nothing happens without the word, and a window nobody
                # answers still ends in a refusal when it expires.
                name, action, _ = pending[0]
                said = strip_wake(found.text) if found.tag == TAG_WAKE else found.text.strip()
                # [unk] dropped first, as the matcher does: it is what the
                # decoder emits for a word outside the grammar, so an answer
                # with any noise around it arrives as "[unk] confirm" and would
                # otherwise never be equal to the word on its own
                heard = [word for word in said.split() if word != '[unk]']
                # the word alone, said once or repeated: "confirm confirm" was
                # heard at a race and refused for not being exactly one word,
                # and the race went on. Three is as many as anyone says it.
                if heard and len(heard) <= 3 and set(heard) == {CONFIRM_WORD}:
                    pending[0] = None
                    log.write('CONFIRM', '{} confirmed'.format(name), echo=False)
                    beep('ok')
                    run_action(name, action)
                else:
                    log.write('CONFIRM', "ignored '{}' while confirming {}".format(said, name),
                              echo=False)
                continue
            if (found.tag == TAG_NAME_ONLY and speaker_vectors
                    and args.name_only_threshold is not None):
                found = voiced_name(found)
            if (found.tag == TAG_WAKE and speaker_vectors
                    and args.speaker_threshold is not None):
                score = speaker_score(speaker_vectors, found.result.get('spk'))
                frames = found.result.get('spk_frames') or 0
                lead = [w for w in found.text.split(WAKE_PHRASE, 1)[0].split() if w != '[unk]']
                if (score is not None and score < args.speaker_threshold
                        and (frames > SPEAKER_JUDGE_MAX_FRAMES
                             or frames < SPEAKER_JUDGE_MIN_FRAMES or lead or over_reply)):
                    log.write('SPEAKER', 'not judged: score={:.3f} frames={} words before={}{}'.format(
                        score, frames, len(lead), ' over reply' if over_reply else ''),
                        echo=False)
                elif score is not None and score < args.speaker_threshold:
                    # someone else's wake phrase: no tone, no window, nothing.
                    # The queue was held on the partial, and has to be let go.
                    stats['other_voice'] += 1
                    resume_queue('not the operator')
                    log.write(TAG_WAKE_OTHER, "score={:.3f} below {:.2f} text='{}'".format(
                        score, args.speaker_threshold, found.text), echo=False)
                    print(ERASE + C_DIM + 'not the operator ({:.3f})'.format(score) + C_OFF)
                    continue
            listening = time.monotonic() < armed_until[0] or armed_spoke[0]
            retrying = time.monotonic() < retry_until[0] or retry_spoke[0]
            armed_spoke[0] = retry_spoke[0] = False
            if found.tag == TAG_WAKE:
                stats['wake'] += 1
                retry_until[0] = 0.0
                rest = strip_wake(found.text)
                # a new wake starts over and drops whatever was held, unless it
                # came alone: then it reopens the window for the rest
                if rest:
                    carry[0] = None
            elif (found.tag == TAG_NAME_ONLY and speaker_vectors
                    and args.name_only_threshold is not None):
                # the name without "hey" was judged above and refused; inside a
                # window it is no more a command than outside one
                continue
            elif carry[0]:
                # the rest of a command held from the last utterance
                rest = found.text.strip()
                joined = '{} {}'.format(carry[0], rest)
                if (len(rest.split()) < 2 and commands.match(joined)[0] is None
                        and not commands.could_extend(joined)):
                    continue
                carry[0] = None
                rest = joined
            elif retrying:
                # a fail tone has just sounded, and the operator says the command
                # again without the wake phrase. Only a command counts: anything
                # else is let go silently, so the timer's speech cannot chain
                # one fail tone into the next
                rest = found.text.strip()
                if commands.match(rest)[0] is None:
                    continue
                retry_until[0] = 0.0
                log.write('RETRY', "taken without the wake phrase text='{}'".format(rest),
                          echo=False)
            elif listening:
                # the wake phrase came in an earlier breath, so this utterance is
                # the command on its own and needs no wake word of its own
                rest = found.text.strip()
                # stray single words decoded from noise must not burn the window;
                # a word that is a whole command on its own is not stray
                if len(rest.split()) < 2 and commands.match(rest)[0] is None:
                    continue
            else:
                continue
            armed_until[0] = 0.0
            # the wake phrase on its own is an invitation to speak, not a failure
            if not rest:
                silent = found.promoted == NAME_VOICED_NOTE
                if not silent:
                    beep('wake')
                armed_until[0] = time.monotonic() + args.follow_up
                # hold the queue for the whole window: the operator has been
                # promised a chance to speak and should not be talked over
                if not silent:
                    pause_queue(args.follow_up)
                log.write('LISTEN', '{} alone, listening {}{}s{}'.format(
                    'name' if silent else 'wake word', 'silently ' if silent else '',
                    args.follow_up,
                    " for the rest of '{}'".format(carry[0]) if carry[0] else ''), echo=False)
                print(ERASE + C_DIM + 'listening' + C_OFF)
                continue
            command, slots = commands.match(rest)
            # a name said and not heard, whether or not what is left is a command
            # on its own: "fastest speed for" is one, "how many laps for" is not
            if missed_pilot(rest) and (command is None or 'pilot' not in slots):
                stats['unmatched'] += 1
                log.write('MISSED', "no pilot after '{}' text='{}'".format(
                    DANGLING_WORD, rest), echo=False)
                print(ERASE + C_DIM + 'no pilot heard in {!r}'.format(rest) + C_OFF)
                respond(MISSED_PILOT)
                continue
            if not command and slots == 'no match' and commands.could_extend(rest):
                # the start of a command, with the rest in the next breath
                carry[0] = rest
                armed_until[0] = time.monotonic() + args.follow_up
                pause_queue(args.follow_up)
                log.write(TAG_HOLD, "'{}' held, listening {}s for the rest".format(
                    rest, args.follow_up), echo=False)
                print(ERASE + C_DIM + 'listening for the rest of {!r}'.format(rest) + C_OFF)
                continue
            if not command:
                stats['unmatched'] += 1
                beep('fail')
                if not args.reprompt:
                    resume_queue('nothing understood')
                log.write('NOMATCH', "reason={} text='{}'".format(slots, rest), echo=False)
                print(ERASE + C_DIM + 'no command in {!r} ({})'.format(rest, slots) + C_OFF)
                open_retry()
                # the fail tone has already said everything that needs saying, and
                # it says it immediately and locally
                if args.reprompt:
                    respond(NOT_UNDERSTOOD)
                continue
            stats['ran'] += 1
            beep('ok')
            log.write('COMMAND', 'name={} slots={}'.format(command.name, slots))
            if command.name != 'repeat':
                ctx['last_command'] = (command, slots)
            ctx['pilot_id'] = None
            ctx['if_empty'] = None
            reply = command.handler(ctx, slots)
            if isinstance(reply, Action):
                if not reply.confirm:
                    run_action(command.name, reply)
                    continue
                # The window cannot open until the question has been asked and
                # the microphone is live again, or the answer lands in the mute
                # and is thrown away, which looks exactly like not being heard.
                #
                # Asked locally, where the length of it is known exactly rather
                # than estimated from the text and guessed at for when the
                # browser will get round to saying it. The fallback still goes
                # through the server, and pays for that in both directions.
                speaking = 0.0
                clip = confirm_clips.get(reply.confirm)
                if clip is not None:
                    # let the acknowledgement tone finish first: sd.play stops
                    # whatever is already sounding, so speaking over it would cut
                    # the tone off rather than mix with it
                    remaining = tone_until[0] + args.reply_gap - time.monotonic()
                    if remaining > 0:
                        time.sleep(remaining)
                    speaking = beeper.say(clip, SAMPLE_RATE)
                    listener.mute(speaking)
                    log.write('CONFIRM', 'asked locally, {:.1f}s'.format(speaking), echo=False)
                if not speaking:
                    # no local speech, or the output device would not take it
                    speaking = respond(reply.confirm) + SPEAK_START_SEC
                    listener.mute(speaking)
                deadline = time.monotonic() + speaking + CONFIRM_WAIT_SEC
                pending[0] = (command.name, reply, deadline)
                pause_queue(deadline - time.monotonic(), refresh=True)
                log.write('CONFIRM', 'asked for {}, answer within {:.1f}s'.format(
                    command.name, speaking + CONFIRM_WAIT_SEC), echo=False)
                print(ERASE + C_DIM + 'say "{}" to confirm'.format(CONFIRM_WORD) + C_OFF)
                continue
            if not reply:
                # a handler that fetched its own value and found none. The fail
                # tone is the whole answer: nothing was spoken, so nothing muted
                # the microphone, and the speak queue has to be let go here
                # because respond() is what normally releases it.
                # a race-management command that the state of the race rules
                # out, or a query whose value came back empty. The tone is the
                # same either way; only the wording of the log differs
                why = 'refused' if command.name in RACE_COMMANDS else 'no data'
                beep('fail')
                resume_queue('{} for {}'.format(why, command.name))
                log.write('NOTHING', 'name={} {}'.format(command.name, why), echo=False)
                print(ERASE + C_DIM + '{}: {}'.format(why, command.name) + C_OFF)
                continue
            respond(reply, ctx.get('pilot_id'), ctx.get('if_empty'))
    except KeyboardInterrupt:
        pass
    except Exception as ex:
        log.write('ERROR', str(ex), echo=False)
        raise
    finally:
        # never walk away leaving the browser silenced
        resume_queue('assistant stopping')
        runtime = time.monotonic() - started
        summary = 'runtime={:.1f}s wake={} ran={} unmatched={} other_voice={} name_voiced={}'.format(
            runtime, stats['wake'], stats['ran'], stats['unmatched'], stats['other_voice'],
            stats['name_voiced'])
        log.write('STOP', summary, echo=False)
        print(ERASE)
        print(summary)
        print('Log written to {}'.format(log_path))
        client.disconnect()
        log.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
