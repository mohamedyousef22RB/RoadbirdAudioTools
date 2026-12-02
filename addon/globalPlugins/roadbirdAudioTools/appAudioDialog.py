# -*- coding: utf-8 -*-
# Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
# Roadbird Audio Tools - window to choose, for one application, its output device,
# its input device and whether its microphone is muted.

import traceback

import addonHandler
import gui
import ui
import wx
from gui import guiHelper

from . import appAudio

addonHandler.initTranslation()


class AppAudioDialog(wx.Dialog):
	"""Three lists (application, output device, input device) and a mute check box."""

	def __init__(self, parent, plugin, apps, selectExeName=None):
		# Translators: Title of the window used to choose the audio devices of an application.
		super().__init__(parent, title=_("Application audio devices"))
		self.plugin = plugin
		self.apps = apps
		self.outputDevices = []
		self.inputDevices = []
		self._loading = False

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Label of the list of applications that use audio.
		self.appChoice = helper.addLabeledControl(_("&Application:"), wx.Choice, choices=[])
		# Translators: Label of the list of output devices (speakers, headphones).
		self.outputChoice = helper.addLabeledControl(_("&Output device:"), wx.Choice, choices=[])
		# Translators: Label of the list of input devices (microphones).
		self.inputChoice = helper.addLabeledControl(_("&Input device:"), wx.Choice, choices=[])
		# Translators: Check box that mutes the microphone only for the chosen application.
		self.micMuteCheck = helper.addItem(wx.CheckBox(self, label=_("&Mute the microphone for this application")))

		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		# Translators: Button that applies the choices and closes the window.
		self.okButton = buttons.addButton(self, id=wx.ID_OK, label=_("&OK"))
		# Translators: Button that applies the choices and keeps the window open.
		self.applyButton = buttons.addButton(self, id=wx.ID_APPLY, label=_("&Apply"))
		# Translators: Button that reads the list of applications and devices again.
		self.refreshButton = buttons.addButton(self, label=_("&Refresh"))
		# Translators: Button that closes the window without applying.
		self.closeButton = buttons.addButton(self, id=wx.ID_CANCEL, label=_("&Close"))
		helper.addItem(buttons)

		mainSizer.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		mainSizer.Fit(self)
		self.SetSizer(mainSizer)
		self.SetEscapeId(wx.ID_CANCEL)
		self.okButton.SetDefault()

		self.appChoice.Bind(wx.EVT_CHOICE, self.onAppChanged)
		# Changes take effect as soon as they are made, with no need for OK or Enter.
		self.outputChoice.Bind(wx.EVT_CHOICE, self.onOutputChanged)
		self.inputChoice.Bind(wx.EVT_CHOICE, self.onInputChanged)
		self.micMuteCheck.Bind(wx.EVT_CHECKBOX, self.onMicMuteChanged)
		self.okButton.Bind(wx.EVT_BUTTON, self.onOk)
		self.applyButton.Bind(wx.EVT_BUTTON, self.onApply)
		self.refreshButton.Bind(wx.EVT_BUTTON, self.onRefresh)
		self.closeButton.Bind(wx.EVT_BUTTON, self.onClose)
		self.Bind(wx.EVT_CLOSE, self.onClose)

		self.fillDevices()
		self.fillApps(selectExeName)
		self.Fit()
		self.CentreOnScreen()

	# ------------------------------------------------------------------ data

	def fillDevices(self):
		"""Loads the device lists. The first entry of each list means 'follow the system default'."""
		self.outputDevices = appAudio.listDevices(appAudio.FLOW_RENDER)
		self.inputDevices = appAudio.listDevices(appAudio.FLOW_CAPTURE)
		# Translators: First entry of the device lists: the application uses what Windows uses.
		default = _("Windows default")
		self.outputChoice.Set([default] + [device.name for device in self.outputDevices])
		self.inputChoice.Set([default] + [device.name for device in self.inputDevices])

	def fillApps(self, selectExeName=None):
		self.appChoice.Set([app.label for app in self.apps])
		index = 0
		if selectExeName:
			for position, app in enumerate(self.apps):
				if appAudio.stemOf(app.exeName).lower() == appAudio.stemOf(selectExeName).lower():
					index = position
					break
		if self.apps:
			self.appChoice.SetSelection(index)
			self.loadCurrentChoices()

	def currentApp(self):
		index = self.appChoice.GetSelection()
		if index == wx.NOT_FOUND or index >= len(self.apps):
			return None
		return self.apps[index]

	def loadCurrentChoices(self):
		"""Shows the settings the selected application has right now."""
		app = self.currentApp()
		if app is None:
			return
		self._loading = True
		try:
			for flow, devices, choice in (
				(appAudio.FLOW_RENDER, self.outputDevices, self.outputChoice),
				(appAudio.FLOW_CAPTURE, self.inputDevices, self.inputChoice),
			):
				selected = 0
				try:
					current = appAudio.getAppDeviceId(app, flow)
				except Exception:
					current = ""
				if current:
					for position, device in enumerate(devices):
						if device.id.lower() == current.lower():
							selected = position + 1
							break
				choice.SetSelection(selected)
			self.micMuteCheck.SetValue(self.plugin.isMicMuted(app.exeName))
		finally:
			self._loading = False

	# ---------------------------------------------------------------- events

	def onAppChanged(self, evt):
		self.loadCurrentChoices()

	def onRefresh(self, evt):
		current = self.currentApp()
		try:
			self.apps = appAudio.listApps()
			self.fillDevices()
		except Exception:
			self.plugin.reportError(traceback.format_exc())
			return
		if not self.apps:
			# Translators: Spoken when the list is empty after refreshing.
			ui.message(_("No open application was found."))
			self.appChoice.Set([])
			return
		self.fillApps(current.exeName if current else None)
		# Translators: Spoken after the lists were refreshed.
		ui.message(_("Refreshed"))

	def applyDevice(self, flow):
		"""Sends the application to the device chosen in the list, if it is not already there."""
		app = self.currentApp()
		if app is None:
			return
		if flow == appAudio.FLOW_RENDER:
			choice, devices = self.outputChoice, self.outputDevices
		else:
			choice, devices = self.inputChoice, self.inputDevices
		index = choice.GetSelection()
		if index == wx.NOT_FOUND:
			return
		wanted = devices[index - 1].id if index > 0 else ""
		if wanted.lower() != self._currentId(app, flow):
			appAudio.setAppDevice(app, flow, wanted)

	def applyMicMute(self):
		app = self.currentApp()
		if app is not None:
			self.plugin.setMicMuted(app.exeName, self.micMuteCheck.IsChecked())

	def _live(self, action):
		"""Runs one change made in the window right away. The new choice is read out by NVDA
		itself, so nothing is spoken here unless it fails."""
		if self._loading:
			return
		try:
			action()
		except Exception:
			self.plugin.reportError(traceback.format_exc())

	def onOutputChanged(self, evt):
		self._live(lambda: self.applyDevice(appAudio.FLOW_RENDER))

	def onInputChanged(self, evt):
		self._live(lambda: self.applyDevice(appAudio.FLOW_CAPTURE))

	def onMicMuteChanged(self, evt):
		self._live(self.applyMicMute)

	def apply(self):
		"""Applies the three settings again (OK and Apply). Returns True when it worked."""
		app = self.currentApp()
		if app is None:
			return False
		problems = []
		for action in (
			lambda: self.applyDevice(appAudio.FLOW_RENDER),
			lambda: self.applyDevice(appAudio.FLOW_CAPTURE),
			self.applyMicMute,
		):
			try:
				action()
			except Exception:
				problems.append(traceback.format_exc())
		if problems:
			self.plugin.reportError("\n".join(problems))
			return False
		# Translators: Spoken after the choices were applied. {app} is the application name.
		ui.message(_("Applied for {app}. If you do not hear the change, pause and resume the sound "
			"or restart the recording in that application.").format(app=app.name))
		return True

	def _currentId(self, app, flow):
		try:
			return appAudio.getAppDeviceId(app, flow).lower()
		except Exception:
			return None

	def onApply(self, evt):
		self.apply()

	def onOk(self, evt):
		if self.apply():
			self.close()

	def onClose(self, evt):
		self.close()

	def close(self):
		self.plugin.dialogClosed()
		self.Destroy()
