# Voice commands

## Some of the commands

    "Hey RotorHazard, what is the race time?"
    "Hey RotorHazard, who is the leader?"
    "Hey RotorHazard, what is the fastest lap?"
    "Hey RotorHazard, what is the last lap for David?"
    "Hey RotorHazard, what is the lineup?"
    "Hey RotorHazard, callout three"

These need to be
[enabled in the configuration](setup.md#allowing-changes-to-races):

    "Hey RotorHazard, start the race"
    "Hey RotorHazard, stop the race"
    "Hey RotorHazard, save the race"
    "Hey RotorHazard, delete the last lap for David"
    "Hey RotorHazard, you missed the last lap by David"

## All of the commands

Say "Hey RotorHazard" and the command, either in one breath or as two -- the
wake phrase on its own answers with a tone and then listens -- you have 3
seconds to start the command, and one you are still saying then is waited for.
A command broken by a pause works too: "races" ... "ET won" is the start of a
command, so the first part is held for a few seconds and joined to the next
thing you say (logged as `HOLD`); the fail tone sounds only if nothing that
finishes it follows. "Hey RotorHazard" said again on its own keeps what is held
and listens again for the rest. After the fail tone, for the same few seconds, the command
said again without "Hey RotorHazard" is taken (logged as `RETRY`).
The words below are the ones that matter; anything else in the sentence is
ignored, so "what is the current race format" and "race format" both work.

    race time               time on the race clock, or that no race is running
    round                   current round number
    heat                    name of the current heat
    fastest lap             fastest lap of the race, and who flew it
    fastest speed           fastest speed of the race, and who flew it
    fastest lap tonight     fastest lap of the whole event, and who flew it
    fastest speed tonight   fastest speed of the whole event, and who flew it
    leader / leading        who is leading the race
    winner                  who won the race
    previous winner         who won the race before this one
    result                  the race result message
    lap totals              each pilot's lap count (co-op races)
    co-op race target       the target laps or time (co-op races)
    lineup / current heat   the pilots in the current heat
    frequencies             each pilot's frequency assignment
    race format             the race format the timer is set to
    race status             where the race stands: staging, who is leading, stopped
    callout <number>        plays that numbered callout from the Run page
    time                    the time of day
    version                 the RotorHazard server version, then the assistant's
    can you hear me         answers "Yes, I can hear you", to test the path
    give me a test (count)  the timer says "Testing 1, 2, 3"
    count to <number> / give me a test count to <number>
                            "Testing" and a count to that number -- up to ten,
                            or up to the number of callouts if more; "say"
                            or "speak" work in place of "give"
    repeat (that) / say that again
                            asks the last question again; a command that
                            changed the race is never repeated

Thirteen more name a pilot in the current heat:

    how many laps for <pilot>     laps they have completed
    how many laps for <pilot> today   their laps over the whole event
    what lap is <pilot> on        the lap number they are on
    fastest lap for <pilot>       their fastest lap of the race
    fastest speed for <pilot>     their fastest speed
    fastest lap today for <pilot>     their fastest lap of the whole event
    fastest speed today for <pilot>   their fastest speed of the whole event
    what position is <pilot>      their position in the race
    how far behind is <pilot>     their gap to the leader
    last lap for <pilot>          their most recent lap time
    last speed for <pilot>        their most recent speed
    average lap for <pilot>       their average lap time
    how many races has <pilot> won    their wins over the whole event

"How many laps has <pilot> completed today" works too, and so do "event" in
place of "today", either side of "laps" ("how many event laps for <pilot>",
"... laps for <pilot> this event"). Over the whole event
means every saved race plus the race in progress until it is saved.

Three more control the race rather than describe it, and act only with
`--race-management-enabled` (or `"race_management_enabled": true` in
config.json). The default is off, and while it is off they answer "race
management is not enabled" instead of acting:

    start race / stage race       starts the race (also "race start")
    stop race                     stops the race (also "race stop")
    save race / save laps         saves the finished race

Each needs "race" right next to the verb, before or after it, so a stray
"start" or "stop" cannot fire one. Starting a race when the last one is finished but unsaved saves it
first and waits for the timer to report itself ready before staging -- the timer
will not start over an unsaved race that has laps, and says nothing when it
declines. Each is refused, with the fail tone, unless the timer is in the right
state: no starting a race while one is running, no saving until one has finished
and not yet been saved. And stopping a race that has not been won yet is read
back for confirmation -- unless Practice Mode is selected on the Run page, or
the race format's name contains "practice", in any case, when it is stopped at
once --

    "Say confirm to stop the race."

-- and happens only if "confirm" is then said on its own, within three seconds of
the question finishing. An answer already being spoken when that runs out is
still heard; the window only closes on silence. Anything else is ignored, and the request lapses with
the fail tone. The question is spoken by the assistant itself, not by the timer,
so it arrives at once rather than whenever the browser next drains its speak
queue. Once the timer reports the race as won it is over in all but name, so
stopping it takes effect immediately -- which includes a co-op race that has met
its benchmark, even though no winner is announced for one.

Two more edit a pilot's laps, behind a separate `--race-modification-enabled`
(or `"race_modification_enabled": true`), since changing the record of a race is
a different permission from running one; with it off they answer "race
modification is not enabled":

    delete the last lap for <pilot>   removes their most recent lap, after
                                      reading the name back and hearing "confirm"
    restore the last lap for <pilot>  puts it back; no confirmation, it is the undo
    undo last delete for <pilot>      the same thing
    undo last delete                  the same, for whoever was deleted last by voice

Both answer with what was done -- "Deleted lap 3 for David" -- with the lap
numbered as the Run page numbers it, or the fail tone when there was nothing to
delete or restore.

The same flag covers the timer's Auto Adjust (it needs a server with the
`auto_adjust_laps` event):

    you missed the last lap by <pilot>        while racing, adds the passes their node
    missed lap <pilot>                        missed and sets its new EnterAt/ExitAt;
    you missed <pilot>'s last lap             once stopped, redoes their laps; with
    you missed the last crossing for <pilot>  no current race, redoes their run in
    you missed <pilot>'s last crossing        the last saved race
    recover the last lap for <pilot>
    recover <pilot>'s last lap
    do auto marshaling for <pilot>
    perform auto marshal laps for <pilot>
    undo marshaling for <pilot>               takes the last one back
    delete the lap you added for <pilot>      the same thing
    undo marshaling                           the same, for whoever was adjusted last by voice

None asks for confirmation. The answers are "Recovered lap 5 for David, 23.4
seconds" (or "Recovered 2 laps for David, 23.4 and 25.1 seconds"), "No missed
lap found for David" (nothing is changed then), "Re-marshaled David, 9 laps"
after the race, and "Removed recovered lap for David" or "Undid marshaling for
David" for the undo. The fail tone means the timer refused, with its reason in
the log as `MARSHAL`.

With no race flying or stopped unsaved, the commands work on the most recently
saved race: "David was not in the last saved race" if they were not, "There is no
saved race" if nothing has been saved. Saving usually moves the timer on to the
next heat, so the names of the heat last raced stay recognized, for these
commands only, until the next race starts. After a restart only the current
heat's names are known, so a pilot from the saved race is reached only if they
are in the current heat too.

## Pilot names

The pilot names come from the seats in the current heat and are re-derived when
the heat changes, or a pilot is added to or removed from the heat already
selected -- the server broadcasts both, so nothing is polled -- and the console
shows the heat it picked up:

    heat 2: Charlie, Geovani

They are not listed in commands.txt. Only the heat's pilots
are loaded rather than the whole roster: every word in the grammar is something
noise can be mistaken for. See [callsign_test.py](test-programs.md#callsign_testpy)
for how a callsign is turned into words the recognizer can produce.

A name the recognizer cannot hear -- a pilot not in the heat, or one it simply
missed -- is dropped from what it heard. When that leaves a question ending on
"for" ("fastest speed for ...", "how many laps for ...", or the same followed
by "today"), the answer is "I didn't catch the pilot's name" rather than the
same question asked about the whole race, or the fail tone.

"Today", "tonight" and "event" are interchangeable in "fastest lap tonight" and
"fastest speed tonight", and so are
"fastest event lap" and "fastest lap event". All of them mean every saved race
rather than a calendar day, so it is really "since results were last cleared".

Every answer is spoken by the RotorHazard server, so a browser must be on a
RotorHazard page with speech enabled to hear it. Phrasings live in
commands.txt and can be edited without touching code; see
[Declaring commands](customizing.md#declaring-commands).

---

[Back to the README](../README.md)
