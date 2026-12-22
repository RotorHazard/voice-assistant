# RotorHazard Voice Assistant

A voice assistant that lets a RotorHazard operator control the timer by voice.
It runs as a stand-alone program (written in Python), and is compatible with RotorHazard server version 4.6.0 or later.
It recognizes a defined set of vocabulary words, and does not need an internet connection to operate.

Say "Hey RotorHazard" and a command, and the timer responds. Some examples:

    "Hey RotorHazard, start the race"
    "Hey RotorHazard, what's the fastest lap?"
    "Hey RotorHazard, you missed the last lap for David"
    "Hey RotorHazard, delete David's last lap"

## Quick start

1. Install [Python](https://www.python.org/downloads/), version 3.10 or later (if not already installed).

2. Get the code:

        git clone https://github.com/RotorHazard/voice-assistant.git
        cd voice-assistant

   Or download it as a ZIP file from the green "Code" button on the
   [project page](https://github.com/RotorHazard/voice-assistant), and unzip it.

3. Install the Python packages and a speech model:

        python -m pip install -r requirements.txt
        python get_model.py lgraph

4. Copy `config.example.json` to `config.json`, and set `server` to the timer's
   address and `username` and `password` to its admin credentials.

   By default the voice assistant is in "read only" mode: it answers questions,
   but cannot control races or change laps. To let it, see
   [Allowing changes to races](doc/setup.md#allowing-changes-to-races).

5. Open a page for the RotorHazard timer in a browser with speech enabled. The answers are spoken there.

6. Start the assistant, wait for the ready tone, and say "Hey RotorHazard, can
   you hear me":

        python assistant.py

To try it without a timer (simulation mode), see
[Running without a timer](doc/setup.md#running-without-a-timer).

## Documentation

- [Setup and configuration](doc/setup.md): installing, `config.json`,
  [log files](doc/setup.md#log-files), options and feedback tones
- [Voice commands](doc/commands.md): every command, and how pilot names work
- [Recognizing the operator's voice](doc/operator-voice.md): ignoring other
  people's voices
- [How listening works](doc/recognition.md): reading the status line and the log
- [Changing the commands](doc/customizing.md): editing `commands.txt`, and the
  project's files
- [Test programs](doc/test-programs.md): testing the microphone, the speech and
  pilot callsigns

---

Developed with assistance from Claude Code
