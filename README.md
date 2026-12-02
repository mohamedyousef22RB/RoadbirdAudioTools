# Roadbird Audio Tools

[العربية](README.ar.md)

An add-on for the [NVDA](https://www.nvaccess.org/) screen reader that brings together the audio tools a blind computer user needs every day:

- **Volume control for each application**, with spoken state: name, playing or not, muted, and volume in percent.
- **Output and input device for each application**: send an application to the speakers, the headphones or another microphone, from one accessible window, with changes applied instantly.
- **Microphone mute for one application**, without touching the others.
- **Recording to MP3** of one application, of NVDA, and of the microphone, in any combination, mixed in one file or as separate files. Start, stop and pause with one key each, with distinctive tones and spoken announcements that are never part of the recording.

## Requirements

- NVDA 2024.1 or newer (tested on NVDA 2026.3.1).
- Windows 10 version 21H2 or newer, or Windows 11, for choosing the devices of an application.
- Windows 11, or Windows 10 build 20348 or newer, for recording one application or NVDA. Recording the microphone alone works on older versions too.

## Installation

1. Open the [Releases page](../../releases/latest) and download the file ending in `.nvda-addon`.
2. With NVDA running, open that file (press Enter on it). NVDA asks to confirm the installation.
3. Restart NVDA when asked.

## Getting started

Only one command has a key by default: **NVDA+Shift+V** turns the volume control on and off. Assign keys to the other commands in the NVDA menu, Preferences, Input gestures, **Roadbird Audio Tools**.

| Command | What it does |
| --- | --- |
| NVDA+Shift+V | Volume control on or off. Left and right arrows choose the application, up and down change its volume, M mutes it. |
| Open the application audio devices window | Choose the output and input device of an application, and mute its microphone. |
| Mute or unmute the microphone for the application you are using | Microphone mute for the application that has the focus. |
| Open the recording settings window | Choose what to record, how to save it, the MP3 quality and the folder. |
| Start or stop a recording with the saved settings | One key does both. |
| Pause or continue the recording | One key does both. Nothing is recorded while paused and the file has no gap. |
| Say how long the recording has been running | Also tells if it is paused. |

## Recording

Set it up once in the recording settings window, then use the start and stop key.

- **What to record**: an application (the one you are using when you start, any open application, or everything except NVDA), NVDA itself (speech and sounds), and the microphone. Each has its own volume from 0 to 200 percent.
- **Save as**: one mixed file, a separate file for each source (handy to edit them afterwards), or both.
- **Quality**: MP3 from 128 to 320 kbps. The MP3 is made with the encoder that comes with Windows. If it cannot be made, the recording is kept as a WAV file, so nothing is lost.
- **Tones and announcements**: a rising tone when the recording starts, a falling one when it ends, shorter ones for pause and continue, together with spoken messages. Each can be switched off. They are played before the recording begins and after it ends, so they are not in the file even when NVDA is recorded.

Recording is done by a separate PowerShell process that is prepared when you start, so NVDA itself is never affected by it.

## Something does not work?

Open an [issue](../../issues/new/choose). Please include the add-on, NVDA and Windows versions and the NVDA log (press NVDA+F1 right after the problem, select all with Ctrl+A and copy with Ctrl+C). When the add-on reports an error it also copies the details to the clipboard, paste them in the issue as well.

## Building from source

The add-on is in the `addon` folder. With Python 3 installed:

```
python build.py
```

creates `dist/roadbirdAudioTools-<version>.nvda-addon`.

## Releasing a new version

1. Change `version` in `addon/manifest.ini` and describe the changes in `CHANGELOG.md`.
2. Commit, then create the tag and push it:

```
git tag v<version>
git push origin v<version>
```

GitHub then builds the add-on and publishes it on the Releases page by itself.

## Copyright and license

Copyright (C) 2026 Mohamed Yousef.

Roadbird Audio Tools is free software, released under the [GNU General Public License](LICENSE), version 2 or (at your option) any later version, like NVDA itself. You may use, study and share it, and change it, provided that your changed versions are shared under the same license and keep the copyright notices.
