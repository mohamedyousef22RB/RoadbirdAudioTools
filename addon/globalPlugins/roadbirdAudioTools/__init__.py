# *-* coding: utf-8 *-*
# Roadbird Audio Tools
# An NVDA add-on by Mohamed Yousef.
# Copyright (C) 2026 Mohamed Yousef
#
# This program is free software; you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation; either version 2 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
# even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details. A copy of the license is in the LICENSE file.
#
# Third-party code: pycaw (MIT license), see the notes in the rbpycaw folder.

# System modules
import sys, os
import time
import traceback
# Windows Specific
from comtypes import CLSCTX_ALL

# NVDA core requirements
import globalPluginHandler
import addonHandler
import nvwave
import synthDriverHandler
import api
import speech
import tones
import ui
import wx
import config
from logHandler import log

import gui
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from scriptHandler import script

# Local requirements (Pycaw and its dependencies).
# Any failure here must not stop the add-on from loading, otherwise the user
# gets no feedback at all. The error is kept and reported when the add-on is used.
_loadError = None
AudioUtilities = None
IAudioEndpointVolume = None
IAudioMeterInformation = None
_addonDir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(_addonDir)
try:
	from . import rbpycaw
	from .rbpycaw.pycaw import AudioUtilities, IAudioEndpointVolume, IAudioMeterInformation
except Exception:
	_loadError = traceback.format_exc()
	log.error("Roadbird Audio Tools: unable to load pycaw:\n%s" % _loadError)
finally:
	if _addonDir in sys.path:
		sys.path.remove(_addonDir)
addonHandler.initTranslation()

# Per application devices and microphone mute. Kept apart so that, if this part
# cannot load on some Windows version, the volume control above still works.
# Important: these names must NOT be assigned before the imports below. When a
# package already has an attribute called "appAudio", "from . import appAudio"
# does not load the module, it silently binds that attribute (None).
_appAudioError = None
sys.path.append(_addonDir)
try:
	from . import appAudio
	from .appAudioDialog import AppAudioDialog
	from . import recorder
	from .recordingDialog import RecordingDialog
except Exception:
	appAudio = None
	AppAudioDialog = None
	recorder = None
	RecordingDialog = None
	_appAudioError = traceback.format_exc()
	log.error("Roadbird Audio Tools: unable to load the application audio devices feature:\n%s" % _appAudioError)
finally:
	if _addonDir in sys.path:
		sys.path.remove(_addonDir)


class _Ticker(wx.EvtHandler):
	"""Calls a function every few milliseconds on the main thread."""

	def __init__(self, callback, interval):
		super().__init__()
		self._callback = callback
		self._timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onTimer, self._timer)
		self._timer.Start(interval)

	def _onTimer(self, evt):
		self._callback()

	def stop(self):
		self._timer.Stop()
		self.Unbind(wx.EVT_TIMER)


# Configuration specifications and default section name.
RB_CFG_SECTION = "roadbirdAudioTools"

confspec = {
	"sayVolumeChange": "boolean(default=true)",
	"sayAppChange": "boolean(default=true)",
	"micMutedApps": "string(default='')",
	"recConfigured": "boolean(default=false)",
	"recUseApp": "boolean(default=true)",
	"recApp": "string(default='@focus')",
	"recUseNvda": "boolean(default=false)",
	"recUseMic": "boolean(default=false)",
	"recMicDevice": "string(default='')",
	"recLayout": "string(default='mixed')",
	"recBitrate": "integer(default=192, min=64, max=320)",
	"recAppGain": "integer(default=100, min=0, max=200)",
	"recNvdaGain": "integer(default=100, min=0, max=200)",
	"recMicGain": "integer(default=100, min=0, max=200)",
	"recFolder": "string(default='')",
	"recSpeak": "boolean(default=true)",
	"recTones": "boolean(default=true)",
}
config.conf.spec[RB_CFG_SECTION] = confspec

# message contexts
RB_CTX_ERROR = 1
RB_CTX_APP_CHANGE = 2
RB_CTX_VOLUME_CHANGE = 3

# Below this peak value (0 to 1) a stream is considered silent.
SILENCE_PEAK = 0.0005


def samplePeak(read, samples=4, interval=0.03):
	"""Reads a level meter a few times over about 0.1 s and returns the highest value.
	A single reading can fall in a quiet moment of music or speech. Returns None if it fails."""
	best = 0.0
	for index in range(samples):
		try:
			best = max(best, float(read()))
		except Exception:
			return None
		if best > SILENCE_PEAK:
			break
		if index < samples - 1:
			time.sleep(interval)
	return best


# A fake Process class with mininal implementation to comply to the cycleThroughApps plugin method.

class MasterVolumeFakeProcess(object):
	def __init__(self, name):
		self._name = name
	def name(self):
		return self._name


class MasterVolume(object):
	"""Wraps the default playback device's endpoint volume with the same
	methods that application sessions offer."""

	def __init__(self, name):
		speakers = AudioUtilities.GetSpeakers()
		# Newer pycaw versions wrap the device; take the raw COM device if so.
		speakers = getattr(speakers, "_dev", speakers)
		iface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
		self._endpoint = iface.QueryInterface(IAudioEndpointVolume)
		self._meter = None
		try:
			meterIface = speakers.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
			self._meter = meterIface.QueryInterface(IAudioMeterInformation)
		except Exception:
			log.debugWarning("Roadbird Audio Tools: no level meter on the output device", exc_info=True)
		self.name = name
		self.Process = MasterVolumeFakeProcess(name)

	def GetMute(self):
		return bool(self._endpoint.GetMute())

	def GetPeak(self):
		"""Loudest sample of the whole output right now (0 to 1), None when it cannot be read."""
		if self._meter is None:
			return None
		return samplePeak(self._meter.GetPeakValue)

	def GetMasterVolume(self):
		return self._endpoint.GetMasterVolumeLevelScalar()

	def SetMasterVolume(self, level, context=None):
		self._endpoint.SetMasterVolumeLevelScalar(level, context)

	def getDisplayName(self):
		return self.name

#
# Main global plugin class
#


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: The name of the add-on presented to the user.
	scriptCategory = _("Roadbird Audio Tools")
	volumeChangeStep = 0.02
	enabled = False
	curAppName = None


	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.masterName = _("Master volume")
		self.lastError = _loadError
		self._dialog = None
		self._recordingDialog = None
		self._micTicker = None
		self._recordTicker = None
		self.recorder = None
		if recorder is not None:
			self.recorder = recorder.RecorderController(
				say=ui.message, report=self.reportError, changed=self._recordingChanged,
				playSound=lambda path: nvwave.playWaveFile(path, asynchronous=True))
		self.micMutedApps = set()
		# Used to know when NVDA has finished saying that a recording starts.
		self._speechDoneAction = getattr(synthDriverHandler, "synthDoneSpeaking", None)
		if self._speechDoneAction is not None:
			self._speechDoneAction.register(self._onSynthDone)
		self.readConfiguration()
		NVDASettingsDialog.categoryClasses.append(AudioToolsPanel)
		if hasattr(config, "post_configProfileSwitch"):
			config.post_configProfileSwitch.register(self.handleConfigProfileSwitch)
		else:
			config.configProfileSwitched.register(self.handleConfigProfileSwitch)

	@property
	def master_volume(self):
		"""Created on demand so a change of the default sound device is followed."""
		return MasterVolume(self.masterName)

	def reportError(self, error=None):
		"""Speaks that something failed and copies the technical details to the clipboard."""
		if error is not None:
			self.lastError = error
		details = self.lastError or "Roadbird Audio Tools failed but no details are available."
		log.error("Roadbird Audio Tools error:\n%s" % details)
		short = details.strip().splitlines()[-1] if details.strip() else "no details"
		try:
			api.copyToClip(details)
			copied = True
		except Exception:
			copied = False
		ui.message("Roadbird Audio Tools error: %s. %s" % (
			short,
			"The details were copied to the clipboard." if copied else "See the NVDA log for details."
		))

	def isReady(self):
		"""Checks the add-on can talk to Windows audio. Reports the reason if not."""
		if _loadError:
			self.reportError(_loadError)
			return False
		try:
			self.master_volume
		except Exception:
			self.reportError(traceback.format_exc())
			return False
		return True

	def _onSynthDone(self, *args, **kwargs):
		if self.recorder is not None:
			self.recorder.speechFinished()

	def terminate(self):
		if self._speechDoneAction is not None:
			try:
				self._speechDoneAction.unregister(self._onSynthDone)
			except Exception:
				pass
		if self._recordTicker is not None:
			self._recordTicker.stop()
			self._recordTicker = None
		if self._recordingDialog is not None:
			try:
				self._recordingDialog.Destroy()
			except Exception:
				pass
			self._recordingDialog = None
		if self.recorder is not None:
			self.recorder.terminate()
		if self._micTicker is not None:
			self._micTicker.stop()
			self._micTicker = None
		if self._dialog is not None:
			try:
				self._dialog.Destroy()
			except Exception:
				pass
			self._dialog = None
		if appAudio is not None:
			appAudio.terminate()
		try:
			NVDASettingsDialog.categoryClasses.remove(AudioToolsPanel)
		except ValueError:
			pass
		if hasattr(config, "post_configProfileSwitch"):
			config.post_configProfileSwitch.unregister(self.handleConfigProfileSwitch)
		else:
			config.configProfileSwitched.unregister(self.handleConfigProfileSwitch)
		super().terminate()

	def handleConfigProfileSwitch(self):
		self.readConfiguration()
	def readConfiguration(self):
		self.sayAppChange = config.conf[RB_CFG_SECTION]["sayAppChange"]
		self.sayVolumeChange = config.conf[RB_CFG_SECTION]["sayVolumeChange"]
		saved = config.conf[RB_CFG_SECTION]["micMutedApps"]
		self.micMutedApps = set(name for name in saved.split(",") if name)
		self.updateMicTicker()

	# ---- Application audio devices and microphone mute ----

	def isMicMuted(self, exeName):
		return appAudio.stemOf(exeName).lower() in self.micMutedApps

	def setMicMuted(self, exeName, mute):
		"""Remembers and applies the microphone mute of one program.
		Returns the number of recording sessions that were found for it right now."""
		key = appAudio.stemOf(exeName).lower()
		if mute:
			self.micMutedApps.add(key)
		else:
			self.micMutedApps.discard(key)
		config.conf[RB_CFG_SECTION]["micMutedApps"] = ",".join(sorted(self.micMutedApps))
		found = appAudio.setMicMute(key, mute)
		self.updateMicTicker()
		return found

	def updateMicTicker(self):
		"""While some program has its microphone muted, checks every few seconds that
		its recording sessions (a new one is created each time it starts recording) are muted."""
		needed = bool(self.micMutedApps) and appAudio is not None
		if needed and self._micTicker is None:
			self._micTicker = _Ticker(self.reapplyMicMute, 3000)
		elif not needed and self._micTicker is not None:
			self._micTicker.stop()
			self._micTicker = None

	def reapplyMicMute(self):
		for key in list(self.micMutedApps):
			try:
				appAudio.setMicMute(key, True)
			except Exception:
				log.debugWarning("Roadbird Audio Tools: unable to reapply microphone mute", exc_info=True)

	def dialogClosed(self):
		self._dialog = None

	# ---- Recording ----

	def loadRecordingSettings(self):
		return recorder.RecordingSettings.load(config.conf[RB_CFG_SECTION])

	def saveRecordingSettings(self, settings):
		settings.save(config.conf[RB_CFG_SECTION])
		config.conf[RB_CFG_SECTION]["recConfigured"] = True

	def _recordingChanged(self):
		"""Keeps the polling of the recorder running only while a recording is in progress."""
		busy = self.recorder is not None and self.recorder.isBusy()
		if busy and self._recordTicker is None:
			self._recordTicker = _Ticker(self.recorder.poll, 150)
		elif not busy and self._recordTicker is not None:
			self._recordTicker.stop()
			self._recordTicker = None
		if self._recordingDialog is not None:
			try:
				self._recordingDialog.refreshState()
			except Exception:
				pass

	def startRecording(self, settings):
		"""Returns True when the recorder was launched."""
		try:
			self.recorder.start(settings, self._focusedAppName())
		except recorder.RecorderError as error:
			ui.message(str(error))
			return False
		except Exception:
			self.reportError(traceback.format_exc())
			return False
		# Translators: Spoken as soon as a recording is requested; the real start is announced a moment later.
		ui.message(_("Starting the recording..."))
		return True

	def stopRecording(self):
		try:
			self.recorder.stop()
		except recorder.RecorderError as error:
			ui.message(str(error))
		except Exception:
			self.reportError(traceback.format_exc())

	def recordingDialogClosed(self):
		self._recordingDialog = None

	def openRecordingDialog(self):
		if self.recorder is None:
			self.reportError(_appAudioError)
			return
		if self._recordingDialog is not None:
			try:
				self._recordingDialog.Raise()
				return
			except Exception:
				self._recordingDialog = None
		settings = self.loadRecordingSettings()
		gui.mainFrame.prePopup()
		try:
			self._recordingDialog = RecordingDialog(gui.mainFrame, self, settings)
			self._recordingDialog.Show()
			self._recordingDialog.Raise()
		except Exception:
			self._recordingDialog = None
			self.reportError(traceback.format_exc())
		finally:
			gui.mainFrame.postPopup()

	def toggleRecording(self):
		if self.recorder is None:
			self.reportError(_appAudioError)
			return
		if self.recorder.state == recorder.RecorderController.RECORDING:
			self.stopRecording()
			return
		if self.recorder.isBusy():
			# Translators: Spoken when the recording command is used while a recording is starting or finishing.
			ui.message(_("Please wait, the recorder is busy."))
			return
		if not config.conf[RB_CFG_SECTION]["recConfigured"]:
			# Translators: Spoken the first time the recording command is used, before any settings were saved.
			ui.message(_("Set up the recording settings first, then use the recording command again."))
			self.openRecordingDialog()
			return
		self.startRecording(self.loadRecordingSettings())

	@script(
		# Translators: Describes the command that opens the recording settings window.
		description=_("Opens the recording settings window"),
	)
	def script_recordingDialog(self, gesture):
		wx.CallAfter(self.openRecordingDialog)

	@script(
		# Translators: Describes the command that starts or stops a recording.
		description=_("Starts a recording with the saved settings, or stops the recording in progress"),
	)
	def script_toggleRecording(self, gesture):
		wx.CallAfter(self.toggleRecording)

	def togglePauseRecording(self):
		if self.recorder is None:
			self.reportError(_appAudioError)
			return
		state = self.recorder.state
		if state == recorder.RecorderController.RECORDING:
			try:
				if self.recorder.pauseState is None:
					self.recorder.pause()
				elif self.recorder.pauseState == "paused":
					self.recorder.resume()
				else:
					# Translators: Spoken when the pause command is used while a pause or a resume is still happening.
					ui.message(_("Please wait."))
			except recorder.RecorderError as error:
				ui.message(str(error))
		elif self.recorder.isBusy():
			# Translators: Spoken when a recording is starting or finishing.
			ui.message(_("The recorder is busy."))
		else:
			# Translators: Spoken when no recording is in progress.
			ui.message(_("No recording in progress."))

	@script(
		# Translators: Describes the command that pauses a recording and continues it.
		description=_("Pauses the recording in progress, or continues it if it is paused"),
	)
	def script_togglePauseRecording(self, gesture):
		wx.CallAfter(self.togglePauseRecording)

	@script(
		# Translators: Describes the command that tells how long the recording has been running.
		description=_("Says how long the recording in progress has been running"),
	)
	def script_recordingStatus(self, gesture):
		if self.recorder is not None and self.recorder.state == recorder.RecorderController.RECORDING:
			duration = recorder._durationText(self.recorder.elapsed())
			if self.recorder.isPaused():
				# Translators: Spoken to tell that the recording is paused. {duration} is what was recorded so far.
				ui.message(_("Recording {sources} is paused after {duration}").format(
					sources=self.recorder.sourceText, duration=duration))
			else:
				# Translators: Spoken to tell the length of the running recording.
				ui.message(_("Recording {sources} for {duration}").format(
					sources=self.recorder.sourceText, duration=duration))
		elif self.recorder is not None and self.recorder.isBusy():
			# Translators: Spoken when a recording is starting or finishing.
			ui.message(_("The recorder is busy."))
		else:
			# Translators: Spoken when no recording is in progress.
			ui.message(_("No recording in progress."))

	def _focusedAppName(self):
		try:
			return api.getFocusObject().appModule.appName
		except AttributeError:
			return None

	def openAppAudioDialog(self):
		if appAudio is None:
			self.reportError(_appAudioError)
			return
		if self._dialog is not None:
			try:
				self._dialog.Raise()
				return
			except Exception:
				self._dialog = None
		try:
			apps = appAudio.listApps()
		except Exception:
			self.reportError(traceback.format_exc())
			return
		if not apps:
			# Translators: Spoken when no application is using audio, so there is nothing to choose.
			ui.message(_("No open application was found."))
			return
		gui.mainFrame.prePopup()
		try:
			self._dialog = AppAudioDialog(gui.mainFrame, self, apps, self._focusedAppName())
			self._dialog.Show()
			self._dialog.Raise()
		except Exception:
			self._dialog = None
			self.reportError(traceback.format_exc())
		finally:
			gui.mainFrame.postPopup()

	@script(
		# Translators: Describes the command that opens the window to choose the audio devices of an application.
		description=_("Opens a window to choose the output and input devices of an application and to mute its microphone"),
	)
	def script_appAudioDialog(self, gesture):
		wx.CallAfter(self.openAppAudioDialog)

	@script(
		# Translators: Describes the command that mutes the microphone for the application being used.
		description=_("Mutes or unmutes the microphone only for the application you are using"),
	)
	def script_toggleAppMicMute(self, gesture):
		if appAudio is None:
			self.reportError(_appAudioError)
			return
		appName = self._focusedAppName()
		if not appName:
			# Translators: Spoken when the current application cannot be identified.
			ui.message(_("Unable to retrieve current application."))
			return
		muted = self.isMicMuted(appName)
		try:
			found = self.setMicMuted(appName, not muted)
		except Exception:
			self.reportError(traceback.format_exc())
			return
		if muted:
			# Translators: Spoken when the microphone of an application is unmuted.
			ui.message(_("Microphone unmuted for {app}").format(app=appName))
		elif found:
			# Translators: Spoken when the microphone of an application is muted.
			ui.message(_("Microphone muted for {app}").format(app=appName))
		else:
			# Translators: Spoken when the microphone mute was saved but the application is not recording now.
			ui.message(_("Microphone muted for {app}. It will apply as soon as the application starts using the microphone.").format(app=appName))

	def message(self, ctx, msg, interrupt=False):
		if ctx == RB_CTX_VOLUME_CHANGE and self.sayVolumeChange:
			speech.cancelSpeech() if interrupt else None
			ui.message(msg)
		elif ctx == RB_CTX_APP_CHANGE and self.sayAppChange:
			speech.cancelSpeech() if interrupt else None
			ui.message(msg)
		elif ctx == RB_CTX_ERROR:
			ui.message(msg)
		return

	def getAppNameFromSession(self, session):
		"""Returns an application's name formatted to be presented to the user from a given audio session."""

		name = None
		if session is None:
			return self.masterName
		try:
			name = session.getDisplayName()
		except Exception as e:
			name = session.Process.name().replace(".exe", "")
		return name


	def script_muteApp(self, gesture):
		session,volume = self.findSessionByName(self.curAppName)
		if session is None:
			if self.curAppName != self.masterName:
				# Translators: Spoken message when unablee to change audio volume for the given application.
				self.message(RB_CTX_ERROR, _("Unable to retrieve current application."))
				return
			else:
				# Translators: Cannot mute the master volume.
				self.message(RB_CTX_ERROR, _("Cannot mute the master volume."))
				return

		muted = volume.GetMute()
		volume.SetMute(not muted, None)
		if not muted:
			# Translator: Spoken message indicating that the app's sound is now muted.
			self.message(RB_CTX_VOLUME_CHANGE, _("{app} muted").format(app=self.getAppNameFromSession(session)))
		else:
			# Translators: Spoken message indicating that the app's audio is now unmuted.
			self.message(RB_CTX_VOLUME_CHANGE, _("{app} unmuted").format(app=self.getAppNameFromSession(session)))

	def focusCurrentApplication(self, silent=False):
		obj = api.getFocusObject()
		appName = None
		try:
			appName = obj.appModule.appName
		except AttributeError:
			appName = None
		session,volume = self.findSessionByName(appName)
		if session is None:
			if not silent:
				# Translators: The current application does not pay audio.
				self.message(RB_CTX_ERROR, _("{app} is not playing any sound.").format(app=appName))
			return False
		self.curAppName = appName
		return True

	def script_curAppVolumeUp(self, gesture):
		"""Increases the volume of focused application if it plays audio."""
		if self.focusCurrentApplication() is False:
			return
		self.changeVolume(self.volumeChangeStep)

	def script_curAppVolumeDown(self, gesture):
		"""Decreases the currently focused application's volume."""
		if self.focusCurrentApplication() is False:
			return
		self.changeVolume(-self.volumeChangeStep)

	def script_curAppMute(self, gesture):
		if self.focusCurrentApplication() is False:
			return
		self.script_muteApp(gesture)

	def script_volumeUp(self, gesture):
		"""Increases the volume of the selected application."""
		self.changeVolume(self.volumeChangeStep)
	def script_volumeDown(self, gesture):
		"""Decreases the volume of the selected application."""
		self.changeVolume(-self.volumeChangeStep)

	def script_onVolumeChanged(self, gesture):
		gesture.send()
		try:
			level = self.master_volume.GetMasterVolume()
		except Exception:
			log.error("Roadbird Audio Tools: unable to read master volume", exc_info=True)
			return
		self.message(RB_CTX_VOLUME_CHANGE, str(int(round(round(level, 2)*100, 0)))+'%', True)

	def changeVolume(self, volumeStep):
		session,volume = self.findSessionByName(self.curAppName)
		if volume is None and self.curAppName is not None:
			# Translators: Spoken message when unablee to change audio volume for the given application
			self.message(RB_CTX_ERROR, _("Unable to retrieve current application."))
			return
		newVolume = volume.GetMasterVolume() + volumeStep
		if volumeStep > 0 and newVolume > 1:
			newVolume = 1.0
		elif volumeStep < 0 and newVolume < 0:
			newVolume = 0.0

		volume.SetMasterVolume(newVolume, None)
		# Translators: Message indicating the volume's percentage ("95%").
		self.message(RB_CTX_VOLUME_CHANGE, _("{volume}%").format(volume=int(round(newVolume * 100))))

	def getNavigableSessions(self):
		"""The master volume first, then one entry per application (an application can own several
		sessions, for example a browser). Also returns every session of each application by name."""
		entries = [self.master_volume]
		groups = {}
		for session in AudioUtilities.GetAllSessions():
			if session.Process is None:
				continue
			name = session.Process.name()
			key = name.lower()
			if key in groups:
				groups[key].append(session)
				continue
			groups[key] = [session]
			entries.append(session)
		return entries, groups

	def describeAppState(self, session, groups=None):
		"""Short text such as 'playing sound, 50%' or 'muted, 80%' for an entry of the list."""
		parts = []
		try:
			if isinstance(session, MasterVolume):
				volume = session.GetMasterVolume()
				muted = session.GetMute()
				peak = None if muted else session.GetPeak()
			else:
				group = (groups or {}).get(session.Process.name().lower()) or [session]
				volume = session.SimpleAudioVolume.GetMasterVolume()
				muted = bool(session.SimpleAudioVolume.GetMute())
				peak = None
				if not muted:
					for sibling in group:
						level = samplePeak(lambda sibling=sibling: sibling._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
						if level is not None and (peak is None or level > peak):
							peak = level
						if peak is not None and peak > SILENCE_PEAK:
							break
		except Exception:
			log.debugWarning("Roadbird Audio Tools: unable to read the state of an application", exc_info=True)
			return ""
		if muted:
			# Translators: Spoken for an application whose sound is muted.
			parts.append(_("muted"))
		elif peak is not None:
			if peak > SILENCE_PEAK:
				# Translators: Spoken for an application that is producing sound right now.
				parts.append(_("playing sound"))
			else:
				# Translators: Spoken for an application that is not producing sound right now.
				parts.append(_("not playing sound"))
		# Translators: Spoken volume of an application, in percent.
		parts.append(_("{volume}%").format(volume=int(round(volume * 100))))
		return ", ".join(parts)

	def cycleThroughApps(self, goForward):
		sessions, groups = self.getNavigableSessions()
		count = len(sessions)
		names = [session.Process.name() for session in sessions]
		current = -1
		if self.curAppName:
			wanted = self.curAppName.lower()
			for position, name in enumerate(names):
				if name.lower() == wanted:
					current = position
					break
			if current == -1:
				# The name may come from NVDA ("chrome") and not from the session ("chrome.exe").
				for position, name in enumerate(names):
					if position and wanted in name.lower():
						current = position
						break
		if current == -1:
			target = 0
		else:
			target = (current + (1 if goForward else -1)) % count
		newSession = sessions[target]
		self.curAppName = names[target]
		spoken = self.getAppNameFromSession(newSession)
		state = self.describeAppState(newSession, groups)
		if state:
			# Translators: Spoken when moving between applications: the name, then its state.
			spoken = _("{app}, {state}").format(app=spoken, state=state)
		self.message(RB_CTX_APP_CHANGE, spoken)

	def script_nextApp(self, gesture):
		self.cycleThroughApps(True)

	def script_previousApp(self, gesture):
		self.cycleThroughApps(False)

	def script_toggleVolumeControl(self, gesture):
		if not self.enabled and not self.isReady():
			return
		self.enabled = not self.enabled
		if self.enabled is True:
			tones.beep(660, 100)

			# Next gesture is bound to disable the volume control mode by pressing escape.
			self.bindGesture("kb:escape", "toggleVolumeControl")
			self.bindGesture("kb:control+uparrow", "curAppVolumeUp")
			self.bindGesture("kb:control+downarrow", "curAppVolumeDown")
			self.bindGesture("kb:control+m", "curAppMute")
			self.bindGesture("kb:uparrow", "volumeUp")
			self.bindGesture("kb:downarrow", "volumeDown")
			self.bindGesture("kb:leftarrow", "previousApp")
			self.bindGesture("kb:rightarrow", "nextApp")
			self.bindGesture("kb:m", "muteApp")
			if not self.focusCurrentApplication(True):
				self.curAppName = self.masterName

		else:
			tones.beep(440, 100)
			self.clearGestureBindings()
			self.bindGestures(self.__gestures)

	# Translators: Main script help message.
	script_toggleVolumeControl.__doc__ = _("""Toggle volume control adjustment on or off""")

	def findSessionByName(self, name):
		if name == self.masterName:
			return None,self.master_volume
		sessions = AudioUtilities.GetAllSessions()
		for session in sessions:
			if session.Process is not None:
				pName = session.Process.name()
				if name is None or name.lower() in pName.lower():
					volume = session.SimpleAudioVolume
					return session,volume
		return None,None

	__gestures = {
		"kb:nvda+shift+v": "toggleVolumeControl",
		"kb:volumeDown": "onVolumeChanged",
		"kb:volumeUp": "onVolumeChanged"
	}
# The next class has been adapted from the ScreenCurtain module.


class AudioToolsPanel(SettingsPanel):
	# Translators: This is the label for the Roadbird Audio Tools settings panel.
	title = _("Roadbird Audio Tools")

	def makeSettings(self, settingsSizer):
		sHelper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		self.smSayVolumeChange = sHelper.addItem(wx.CheckBox(self, label=_("&announce volume changes")))
		self.smSayVolumeChange.SetValue(config.conf[RB_CFG_SECTION]["sayVolumeChange"])

		self.smSayAppChange = sHelper.addItem(wx.CheckBox(self, label=_("Announce a&pp names when cycling")))
		self.smSayAppChange.SetValue(config.conf[RB_CFG_SECTION]["sayAppChange"])

	def onSave(self):
		config.conf[RB_CFG_SECTION]["sayVolumeChange"] = self.smSayVolumeChange.IsChecked()
		config.conf[RB_CFG_SECTION]["sayAppChange"] = self.smSayAppChange.IsChecked()
		if hasattr(config, "post_configProfileSwitch"):
			config.post_configProfileSwitch.notify()
		else:
			config.configProfileSwitched.notify()
