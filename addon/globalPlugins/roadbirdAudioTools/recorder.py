# -*- coding: utf-8 -*-
# Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
# Roadbird Audio Tools - recording of the sound of one program, NVDA and/or a microphone to MP3.
#
# The recording itself is done by a helper (recorder/Recorder.ps1 + Recorder.cs) that runs in its
# own PowerShell process. This module prepares its configuration, starts and stops it, and reads
# what it reports. NVDA never touches the audio devices for recording.

import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import wave

import addonHandler

from . import appAudio

addonHandler.initTranslation()

# Process loopback (recording one program) exists from this Windows build on.
MIN_PROCESS_LOOPBACK_BUILD = 20348

BITRATES = (128, 192, 256, 320)
LAYOUT_MIXED = "mixed"
LAYOUT_SEPARATE = "separate"
LAYOUT_BOTH = "both"
LAYOUTS = (LAYOUT_MIXED, LAYOUT_SEPARATE, LAYOUT_BOTH)

# Values of RecordingSettings.appExe that are not a program name.
APP_FOCUSED = "@focus"   # the program that has the focus when the recording starts
APP_ALL = ""             # everything on the computer except NVDA

_CREATE_NO_WINDOW = 0x08000000
_HELPER_START_TIMEOUT = 90   # seconds to compile and open the audio streams


SOUNDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
SOUND_START = "recordStart"
SOUND_STOP = "recordStop"
SOUND_PAUSE = "recordPause"
SOUND_RESUME = "recordResume"


def soundPath(name):
	return os.path.join(SOUNDS_DIR, name + ".wav")


def soundLength(name):
	"""Length in seconds of one of the add-on's tones."""
	try:
		with wave.open(soundPath(name), "rb") as handle:
			return handle.getnframes() / float(handle.getframerate())
	except Exception:
		return 1.0


class RecorderError(Exception):
	"""A problem that can be told to the user as it is."""


def defaultFolder():
	home = os.path.expanduser("~")
	documents = os.path.join(home, "Documents")
	return os.path.join(documents if os.path.isdir(documents) else home, "Roadbird Audio Tools Recordings")


class RecordingSettings(object):
	"""What to record and how. Stored in the NVDA configuration (see load and save)."""

	_KEYS = {
		"useApp": "recUseApp", "appExe": "recApp", "useNvda": "recUseNvda", "useMic": "recUseMic",
		"micDevice": "recMicDevice", "layout": "recLayout", "bitrate": "recBitrate",
		"appGain": "recAppGain", "nvdaGain": "recNvdaGain", "micGain": "recMicGain", "folder": "recFolder",
		"speak": "recSpeak", "tones": "recTones",
	}

	def __init__(self):
		self.useApp = True
		self.appExe = APP_FOCUSED
		self.useNvda = False
		self.useMic = False
		self.micDevice = ""
		self.layout = LAYOUT_MIXED
		self.bitrate = 192
		self.appGain = 100
		self.nvdaGain = 100
		self.micGain = 100
		self.folder = ""
		self.speak = True      # NVDA says that the recording starts and stops
		self.tones = True      # a distinctive tone is played when it starts and when it ends

	@classmethod
	def load(cls, section):
		settings = cls()
		for attribute, key in cls._KEYS.items():
			try:
				value = section[key]
			except KeyError:
				continue
			setattr(settings, attribute, value)
		if settings.layout not in LAYOUTS:
			settings.layout = LAYOUT_MIXED
		if settings.bitrate not in BITRATES:
			settings.bitrate = 192
		if not settings.folder:
			settings.folder = defaultFolder()
		return settings

	def save(self, section):
		for attribute, key in self._KEYS.items():
			section[key] = getattr(self, attribute)

	def anySource(self):
		return bool(self.useApp or self.useNvda or self.useMic)


def _safeName(text):
	text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text or "").strip(" .")
	return text or "Recording"


def _uniquePath(path):
	if not os.path.exists(path):
		return path
	base, extension = os.path.splitext(path)
	number = 2
	while os.path.exists("%s (%d)%s" % (base, number, extension)):
		number += 1
	return "%s (%d)%s" % (base, number, extension)


def _powershellPath():
	root = os.environ.get("SystemRoot", r"C:\Windows")
	path = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
	if not os.path.isfile(path):
		raise RecorderError(_("Windows PowerShell was not found, so recording is not possible on this computer."))
	return path


def _durationText(seconds):
	seconds = int(seconds)
	minutes, seconds = divmod(seconds, 60)
	hours, minutes = divmod(minutes, 60)
	parts = []
	if hours:
		# Translators: Part of a spoken duration.
		parts.append(_("{n} hours").format(n=hours) if hours != 1 else _("1 hour"))
	if minutes:
		# Translators: Part of a spoken duration.
		parts.append(_("{n} minutes").format(n=minutes) if minutes != 1 else _("1 minute"))
	if seconds or not parts:
		# Translators: Part of a spoken duration.
		parts.append(_("{n} seconds").format(n=seconds) if seconds != 1 else _("1 second"))
	return " ".join(parts)


class RecorderController(object):
	"""Starts and stops one recording at a time and keeps track of the helper process.

	say(text) speaks a message. report(details) tells the user about a failure and keeps the
	technical details. changed() is called when the state changes (to refresh a window)."""

	IDLE, STARTING, ANNOUNCING, RECORDING, STOPPING = range(5)

	# After the helper is ready, NVDA says that the recording starts. The recording only begins when
	# that speech is over, so the announcement is not part of it (when NVDA itself is recorded).
	ANNOUNCE_MIN = 0.8      # a "speech finished" signal earlier than this is about older speech
	ANNOUNCE_TAIL = 0.6     # the audio of the speech is still playing for a moment after the signal
	ANNOUNCE_FALLBACK = 6.0 # start anyway if the signal never comes
	TONE_TAIL = 0.15        # extra quiet time after the start tone, before the recording begins

	def __init__(self, say, report, changed=None, playSound=None):
		self._say = say
		self._report = report
		self._changed = changed or (lambda: None)
		self._playSound = playSound
		self.state = self.IDLE
		self.process = None
		self.workDir = None
		self.startedAt = 0.0
		self.beganAt = 0.0
		self.sourceText = ""
		self.lastFiles = []
		self._logHandle = None
		self._paths = {}
		self.recordsNvda = False
		self._announcedAt = 0.0
		self._speechDoneAt = 0.0
		self._stopAnnounced = False
		self.useSpeech = True
		self.useTones = True
		self._toneStartedAt = 0.0
		self._toneName = SOUND_START
		self.pauseState = None       # None, "pausing", "paused" or "resuming"
		self._pausedTotal = 0.0
		self._pauseBeganAt = 0.0

	# ------------------------------------------------------------------ queries

	def isBusy(self):
		return self.state != self.IDLE

	def elapsed(self):
		"""Seconds recorded so far (a pause does not count)."""
		if self.state != self.RECORDING:
			return 0.0
		end = self._pauseBeganAt if self.pauseState in ("paused", "resuming") else time.time()
		return max(0.0, end - self.beganAt - self._pausedTotal)

	def isPaused(self):
		return self.state == self.RECORDING and self.pauseState in ("paused", "resuming")

	def _tone(self, name):
		"""Plays one of the add-on's tones. Returns True when something was played."""
		if not self.useTones or self._playSound is None:
			return False
		try:
			self._playSound(soundPath(name))
			self._toneName = name
			return True
		except Exception:
			return False

	def speechFinished(self):
		"""NVDA's synthesizer finished speaking (may be called from another thread)."""
		self._speechDoneAt = time.time()

	# ------------------------------------------------------------------ start

	def start(self, settings, focusedAppName=None):
		"""Prepares and launches the helper. Raises RecorderError with a message for the user."""
		if self.state != self.IDLE:
			raise RecorderError(_("A recording is already in progress."))
		if not settings.anySource():
			raise RecorderError(_("Choose at least one thing to record: an application, NVDA or the microphone."))
		build = getattr(sys.getwindowsversion(), "build", 0)
		needsLoopback = settings.useApp or settings.useNvda
		if needsLoopback and build < MIN_PROCESS_LOOPBACK_BUILD:
			raise RecorderError(_(
				"Recording the sound of a single application needs Windows 11 or Windows 10 build {build} or newer. "
				"This computer has build {have}."
			).format(build=MIN_PROCESS_LOOPBACK_BUILD, have=build))

		sources = []      # lines "group|label|kind|pid|device|gain"
		labels = {}       # group -> text used in the file names and in speech
		appName = None
		if settings.useApp:
			if settings.appExe == APP_ALL:
				appName = _("All applications")
				sources.append(("app", appName, 1, os.getpid(), "", settings.appGain))
			else:
				wanted = focusedAppName if settings.appExe == APP_FOCUSED else settings.appExe
				if not wanted:
					raise RecorderError(_("The application in use could not be identified."))
				entry = appAudio.findAppByExeName(wanted, includeIdle=True)
				if entry is None:
					raise RecorderError(_("The application {app} is not running.").format(app=appAudio.stemOf(wanted)))
				appName = entry.name
				for pid in appAudio.rootPidsOf(entry):
					sources.append(("app", appName, 0, pid, "", settings.appGain))
			labels["app"] = appName
		if settings.useNvda:
			sources.append(("nvda", "NVDA", 0, os.getpid(), "", settings.nvdaGain))
			labels["nvda"] = "NVDA"
		if settings.useMic:
			# Translators: Name of the microphone track in the spoken summary and in file names.
			micName = _("Microphone")
			sources.append(("mic", micName, 2, 0, settings.micDevice, settings.micGain))
			labels["mic"] = micName

		groups = []
		for source in sources:
			if source[0] not in groups:
				groups.append(source[0])

		folder = settings.folder or defaultFolder()
		try:
			os.makedirs(folder, exist_ok=True)
		except OSError as error:
			raise RecorderError(_("The recordings folder cannot be used: {error}").format(error=error))
		stamp = datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
		title = " + ".join(labels[group] for group in groups)
		base = _safeName("%s %s" % (title, stamp))
		outputs = []      # (config key, final path)
		wantMixed = settings.layout in (LAYOUT_MIXED, LAYOUT_BOTH) or len(groups) == 1
		wantSeparate = settings.layout in (LAYOUT_SEPARATE, LAYOUT_BOTH) and len(groups) > 1
		if wantMixed:
			outputs.append(("out.mixed", _uniquePath(os.path.join(folder, base + ".mp3"))))
		if wantSeparate:
			for group in groups:
				name = "%s - %s.mp3" % (base, _safeName(labels[group]))
				outputs.append(("out.group." + group, _uniquePath(os.path.join(folder, name))))

		helperDir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recorderHelper")
		script = os.path.join(helperDir, "Recorder.ps1")
		if not os.path.isfile(script) or not os.path.isfile(os.path.join(helperDir, "Recorder.cs")):
			raise RecorderError(_("The recorder files are missing from the add-on. Install the add-on again."))
		powershell = _powershellPath()

		workDir = tempfile.mkdtemp(prefix="rbrec_")
		paths = {
			"config": os.path.join(workDir, "config.txt"),
			"stop": os.path.join(workDir, "stop.flag"),
			"started": os.path.join(workDir, "started.txt"),
			"go": os.path.join(workDir, "go.flag"),
			"pause": os.path.join(workDir, "pause.flag"),
			"paused": os.path.join(workDir, "paused.flag"),
			"stopped": os.path.join(workDir, "stopped.flag"),
			"result": os.path.join(workDir, "result.txt"),
			"log": os.path.join(workDir, "helper.log"),
		}
		lines = [
			"stopFile=" + paths["stop"],
			"startedFile=" + paths["started"],
			"goFile=" + paths["go"],
			"pauseFile=" + paths["pause"],
			"pausedFile=" + paths["paused"],
			"stoppedFile=" + paths["stopped"],
			"resultFile=" + paths["result"],
			"workDir=" + workDir,
			"bitrate=%d" % settings.bitrate,
		]
		for source in sources:
			group, label, kind, pid, device, gain = source
			lines.append("source=%s|%s|%d|%d|%s|%.3f" % (group, label.replace("|", "/"), kind, pid, device, gain / 100.0))
		for key, path in outputs:
			lines.append("%s=%s" % (key, path))
		with open(paths["config"], "w", encoding="utf-8", newline="\n") as handle:
			handle.write("\n".join(lines) + "\n")

		self._logHandle = open(paths["log"], "wb")
		try:
			self.process = subprocess.Popen(
				[powershell, "-NoProfile", "-NonInteractive", "-MTA", "-ExecutionPolicy", "Bypass",
				 "-File", script, "-ConfigPath", paths["config"]],
				stdin=subprocess.DEVNULL, stdout=self._logHandle, stderr=subprocess.STDOUT,
				creationflags=_CREATE_NO_WINDOW, cwd=workDir,
			)
		except Exception:
			self._closeLog()
			shutil.rmtree(workDir, ignore_errors=True)
			raise RecorderError(_("The recorder could not be started."))
		self.workDir = workDir
		self._paths = paths
		self.sourceText = title
		self.recordsNvda = bool(settings.useNvda)
		self.useSpeech = bool(settings.speak)
		self.useTones = bool(settings.tones)
		self._toneStartedAt = 0.0
		self.pauseState = None
		self._pausedTotal = 0.0
		self._pauseBeganAt = 0.0
		self._announcedAt = 0.0
		self._speechDoneAt = 0.0
		self._stopAnnounced = False
		self.startedAt = time.time()
		self.state = self.STARTING
		self._changed()

	# ------------------------------------------------------------------ stop

	def stop(self):
		"""Asks the helper to finish. It converts the recording to MP3 and exits."""
		if self.state == self.STARTING:
			raise RecorderError(_("The recording is still starting. Try again in a moment."))
		if self.state not in (self.ANNOUNCING, self.RECORDING):
			return
		try:
			self._writeFlag("go")
			self._writeFlag("stop")
		except OSError:
			raise RecorderError(_("The recording could not be stopped."))
		self.state = self.STOPPING
		self._changed()
		# The "recording stopped" message is spoken by poll() once the helper has really stopped
		# capturing, so that it does not end up at the end of the recording.

	def _writeFlag(self, name):
		with open(self._paths[name], "w") as handle:
			handle.write(name)

	def pause(self):
		"""Stops keeping the sound until resume() is called. The message comes once capturing has really stopped."""
		if self.state != self.RECORDING or self.pauseState is not None:
			return
		try:
			self._writeFlag("pause")
		except OSError:
			raise RecorderError(_("The recording could not be paused."))
		self.pauseState = "pausing"
		self._changed()

	def resume(self):
		"""Announces that the recording continues, then continues once the announcement is over."""
		if self.state != self.RECORDING or self.pauseState != "paused":
			return
		self.pauseState = "resuming"
		now = time.time()
		self._announcedAt = now
		self._toneStartedAt = now if self._tone(SOUND_RESUME) else 0.0
		if self.useSpeech:
			# Translators: Spoken when a paused recording is about to continue.
			self._say(_("Recording resumed"))
		self._changed()

	def _announcementOver(self, now):
		"""True when the announcement and tone just started may be part of the recording from now on."""
		if not self.recordsNvda:
			return True
		speechOver = (not self.useSpeech
			or (self._speechDoneAt >= self._announcedAt + self.ANNOUNCE_MIN
				and now - self._speechDoneAt >= self.ANNOUNCE_TAIL)
			or now - self._announcedAt > self.ANNOUNCE_FALLBACK)
		toneOver = (not self._toneStartedAt
			or now - self._toneStartedAt >= soundLength(self._toneName) + self.TONE_TAIL)
		return speechOver and toneOver

	# ------------------------------------------------------------------ polling

	def poll(self):
		"""Called about twice a second while busy."""
		if self.state == self.IDLE or self.process is None:
			return
		finished = self.process.poll() is not None
		now = time.time()
		if self.state == self.STARTING:
			if os.path.exists(self._paths["started"]):
				started, problems = self._readStarted()
				if started:
					self.sourceText = " + ".join(started)
				for problem in problems[:3]:
					# The details are copied to the clipboard so they can be sent for diagnosis.
					self._report("Could not record: " + problem)
				self.state = self.ANNOUNCING
				self._announcedAt = now
				self._changed()
				# The announcement and the start tone begin together.
				if self._tone(SOUND_START):
					self._toneStartedAt = now
				if self.useSpeech:
					# Translators: Spoken when a recording is about to begin. {sources} lists what is recorded.
					self._say(_("Recording {sources}").format(sources=self.sourceText))
			elif finished:
				self._finish(failedToStart=True)
			elif now - self.startedAt > _HELPER_START_TIMEOUT:
				self._kill()
				self._finish(failedToStart=True)
			return
		if self.state == self.ANNOUNCING:
			if finished:
				self._finish(failedToStart=True)
				return
			if not self._announcementOver(now):
				return
			try:
				self._writeFlag("go")
			except OSError:
				pass
			self.state = self.RECORDING
			self.beganAt = time.time()
			self.pauseState = None
			self._pausedTotal = 0.0
			self._changed()
			return
		if self.state == self.RECORDING:
			if finished:
				# The helper ended by itself: it failed while recording.
				self._finish(failedToStart=False)
			elif self.pauseState == "pausing" and os.path.exists(self._paths["paused"]):
				# Capturing has paused, so the tone and the message are not part of the recording.
				self.pauseState = "paused"
				self._pauseBeganAt = now
				self._tone(SOUND_PAUSE)
				if self.useSpeech:
					# Translators: Spoken when the recording is paused.
					self._say(_("Recording paused"))
				self._changed()
			elif self.pauseState == "resuming" and self._announcementOver(now):
				try:
					os.remove(self._paths["pause"])
				except OSError:
					pass
				self._pausedTotal += now - self._pauseBeganAt
				self.pauseState = None
				self._changed()
		elif self.state == self.STOPPING:
			if os.path.exists(self._paths["stopped"]):
				# Capturing has ended, so the end tone and the message are not part of the recording.
				# They begin together.
				if not self._stopAnnounced:
					self._stopAnnounced = True
					self._tone(SOUND_STOP)
					if self.useSpeech:
						# Translators: Spoken when the recording is stopped and the MP3 file is being made.
						self._say(_("Recording stopped. Making the MP3 file."))
			if finished:
				self._finish(failedToStart=False)

	def _readStarted(self):
		"""What the helper says it started: (names of what is recorded, problems)."""
		started, problems = [], []
		try:
			with open(self._paths["started"], encoding="utf-8-sig") as handle:
				for line in handle.read().splitlines():
					key, _sep, value = line.partition("=")
					if key == "started":
						for name in value.split("|"):
							if name and name not in started:
								started.append(name)
					elif key == "warn":
						problems.append(value)
		except OSError:
			pass
		return started, problems

	def _kill(self):
		try:
			self.process.kill()
		except Exception:
			pass

	def _closeLog(self):
		if self._logHandle is not None:
			try:
				self._logHandle.close()
			except Exception:
				pass
			self._logHandle = None

	def _readResult(self):
		result = {"files": [], "warnings": [], "errors": [], "seconds": 0}
		try:
			with open(self._paths["result"], encoding="utf-8-sig") as handle:
				for line in handle.read().splitlines():
					key, _sep, value = line.partition("=")
					if key == "file":
						result["files"].append(value)
					elif key == "warn":
						result["warnings"].append(value)
					elif key == "error":
						result["errors"].append(value)
					elif key == "seconds":
						try:
							result["seconds"] = int(value)
						except ValueError:
							pass
		except OSError:
			return None
		return result

	def _readLog(self):
		self._closeLog()
		try:
			with open(self._paths["log"], encoding="utf-8", errors="replace") as handle:
				return handle.read().strip()
		except OSError:
			return ""

	def _finish(self, failedToStart):
		result = self._readResult()
		log = self._readLog()
		workDir = self.workDir
		self.process = None
		self.workDir = None
		self.state = self.IDLE
		files = [path for path in (result or {}).get("files", []) if os.path.isfile(path)]
		self.lastFiles = files
		self._changed()
		try:
			if result is None or (failedToStart and not files):
				details = "The recorder stopped without a result."
				if result and result["errors"]:
					details = "\n".join(result["errors"])
				elif log:
					details = log
				self._report("Recording failed.\n" + details)
				return
			for warning in result["warnings"][:3]:
				# Translators: Spoken after a recording when something was not perfect.
				self._say(_("Warning: {text}").format(text=warning))
			if files:
				folder = os.path.dirname(files[0])
				if len(files) == 1:
					# Translators: Spoken when a recording was saved. {name} is the file name, {duration} how long it is.
					self._say(_("Saved {name}, {duration}").format(name=os.path.basename(files[0]),
						duration=_durationText(result["seconds"])))
				else:
					# Translators: Spoken when several files were saved. {count} files, {folder} the folder.
					self._say(_("Saved {count} files in {folder}").format(count=len(files), folder=folder))
			else:
				errors = result["errors"] or ["no file was saved"]
				self._report("Recording failed.\n" + "\n".join(errors))
				return
			if result["errors"]:
				self._say(_("Problem: {text}").format(text=result["errors"][0]))
		finally:
			if workDir:
				shutil.rmtree(workDir, ignore_errors=True)

	# ------------------------------------------------------------------ cleanup

	def terminate(self):
		"""NVDA is closing. A running recording is finished (and converted) by the helper alone."""
		if self.state in (self.ANNOUNCING, self.RECORDING) and self._paths.get("stop"):
			try:
				self._writeFlag("go")
				self._writeFlag("stop")
			except OSError:
				pass
		elif self.state == self.STARTING and self.process is not None:
			self._kill()
		self._closeLog()
		self.process = None
		self.state = self.IDLE
