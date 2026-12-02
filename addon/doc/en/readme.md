# Roadbird Audio Tools

## Introduction
Roadbird Audio Tools is an NVDA add-on by Mohamed Yousef. It brings together the audio tools a blind computer user needs every day: volume control for each application, choosing the speakers and the microphone of each application, muting the microphone for one application, and recording sound to MP3 files.

## Volume control
Press NVDA+Shift+V, then use the left and right arrows to move between the applications, and the up and down arrows to change the volume of the one you are on. Press NVDA+Shift+V again to leave. While you move between the applications NVDA says the name, whether it is playing sound at that moment (or is muted) and its volume in percent, for example "Chrome, playing sound, 50%".

## Application audio devices
Choose, for one application, which output device (speakers, headphones) it plays on and which input device (microphone) it records from, like the "App volume and device preferences" page of Windows, but from a simple window. Changes take effect as soon as you move through the lists.

The window lists the applications that are using audio now, then the other open programs marked "not using audio now". The first item of the device lists, "Windows default", makes the application follow the system again. OK applies once more and closes, Apply applies and stays, Refresh reads the lists again, and Close or Escape leaves.

Some applications need their sound to be paused and resumed (or their recording restarted) before they use the new device. This needs Windows 10 21H2 or Windows 11.

## Microphone mute for one application
Use the check box in the audio devices window, or the command for it, while the application has the focus. The choice is remembered and applied every time the application starts recording.

## Recording to MP3
Record the sound of one application, the sound of NVDA and the microphone, in any combination. Recording an application records only that application, which is useful, for example, to record a game without hearing anything else.

### Recording settings
Open the recording settings window to choose what to record and how to save it. It only sets things up, recording is started with its own command.

- Record an application: the one you are using when the recording starts, any application that is open, or all applications without NVDA.

- Record NVDA: its speech and its sounds.

- Record the microphone: the default one or another.

- A volume (0 to 200 percent) for each of them.

- Save as: one mixed file, a separate file for each source, or both.

- MP3 quality from 128 to 320 kbps, and the folder where the files are saved.

- A rising tone when the recording starts and a falling one when it ends, and the spoken announcements. Each can be switched off.

### Starting, stopping and pausing

- Start or stop the recording with the saved settings: one command does both.

- Pause the recording or continue it: one command does both. Nothing is recorded while it is paused, and the file has no gap.

- Say how long the recording has been running.

The announcement and the start tone are played together, before the recording begins. The end tone and the announcement that it stopped are played after it ends. The same goes for pausing and continuing. So none of them is part of the recording. Anything else NVDA says while recording is part of the NVDA track.

When you stop, the MP3 files are made and NVDA tells you where they are. If an MP3 file cannot be made, the recording is kept as a WAV file.

Recording one application or NVDA needs Windows 11, or Windows 10 build 20348 or newer. The recording is done by a separate process, so NVDA itself is never affected by it.

## Commands
Only one command has a default key. Assign keys to the others in the NVDA menu, Preferences, Input gestures, Roadbird Audio Tools.

- NVDA+Shift+V: volume control on or off.

- Open the application audio devices window.

- Mute or unmute the microphone for the application you are using.

- Open the recording settings window.

- Start or stop a recording with the saved settings.

- Pause or continue the recording.

- Say how long the recording has been running.

## Copyright and license
Copyright (C) 2026 Mohamed Yousef. Roadbird Audio Tools is free software, released under the GNU General Public License, version 2 or (at your option) any later version. The license text is in the LICENSE.txt file of the add-on. The source code is at https://github.com/mohamedyousef22RB/RoadbirdAudioTools. It includes a modified copy of pycaw by Andre Miras and contributors (MIT license).
