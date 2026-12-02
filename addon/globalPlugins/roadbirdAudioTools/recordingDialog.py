# -*- coding: utf-8 -*-
# Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
# Roadbird Audio Tools - recording settings window: what to record (one application, NVDA, the
# microphone), how to save it (one mixed file, separate files, or both), the MP3 quality and the
# folder. It only sets things up. Recording is started and stopped with its own command.

import os
import traceback

import addonHandler
import ui
import wx
from gui import guiHelper

from . import appAudio
from . import recorder

addonHandler.initTranslation()


class RecordingDialog(wx.Dialog):

	def __init__(self, parent, plugin, settings):
		# Translators: Title of the window where the recording is set up.
		super().__init__(parent, title=_("Recording settings"))
		self.plugin = plugin
		self.settings = settings
		self.appValues = []
		self.micDevices = []

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Translators: Check box: record the sound of one application.
		self.appCheck = helper.addItem(wx.CheckBox(self, label=_("Record an &application")))
		# Translators: List of the applications that can be recorded.
		self.appChoice = helper.addLabeledControl(_("A&pplication:"), wx.Choice, choices=[])
		# Translators: Volume of the recorded application, in percent.
		self.appGain = helper.addLabeledControl(_("Application volume (%):"), wx.SpinCtrl, min=0, max=200, initial=100)

		# Translators: Check box: record what NVDA says and plays.
		self.nvdaCheck = helper.addItem(wx.CheckBox(self, label=_("Record &NVDA (speech and sounds)")))
		# Translators: Volume of NVDA in the recording, in percent.
		self.nvdaGain = helper.addLabeledControl(_("NVDA volume (%):"), wx.SpinCtrl, min=0, max=200, initial=100)

		# Translators: Check box: record the microphone.
		self.micCheck = helper.addItem(wx.CheckBox(self, label=_("Record the &microphone")))
		# Translators: List of microphones.
		self.micChoice = helper.addLabeledControl(_("Microphone &device:"), wx.Choice, choices=[])
		# Translators: Volume of the microphone in the recording, in percent.
		self.micGain = helper.addLabeledControl(_("Microphone volume (%):"), wx.SpinCtrl, min=0, max=200, initial=100)

		# Translators: How the recording is saved when more than one thing is recorded.
		self.layoutChoice = helper.addLabeledControl(_("&Save as:"), wx.Choice, choices=[
			# Translators: Option: everything mixed in a single MP3 file.
			_("One mixed file"),
			# Translators: Option: one MP3 file for each thing recorded.
			_("A separate file for each source"),
			# Translators: Option: the mixed file and a file for each source.
			_("The mixed file and a separate file for each source"),
		])
		self.bitrateChoice = helper.addLabeledControl(_("MP3 &quality:"), wx.Choice, choices=[
			# Translators: MP3 quality options. kbps is kilobits per second.
			_("Standard (128 kbps)"), _("High (192 kbps)"), _("Very high (256 kbps)"), _("Maximum (320 kbps)"),
		])
		# Translators: Check box: play a distinctive sound when the recording starts and when it ends.
		self.tonesCheck = helper.addItem(wx.CheckBox(self, label=_("Play a &sound when the recording starts and ends")))
		# Translators: Check box: NVDA says when the recording starts and when it stops.
		self.speakCheck = helper.addItem(wx.CheckBox(self, label=_("Say when the recording starts and &stops")))
		# Translators: The folder where recordings are saved.
		self.folderText = helper.addLabeledControl(_("Recordings &folder:"), wx.TextCtrl)

		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.okButton = buttons.addButton(self, id=wx.ID_OK, label=_("&OK"))
		# Translators: Button to choose the folder where recordings are saved.
		self.browseButton = buttons.addButton(self, label=_("&Browse for folder..."))
		# Translators: Button that opens the recordings folder in Windows.
		self.openButton = buttons.addButton(self, label=_("&Open the folder"))
		self.cancelButton = buttons.addButton(self, id=wx.ID_CANCEL, label=_("&Cancel"))
		helper.addItem(buttons)

		mainSizer.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		mainSizer.Fit(self)
		self.SetSizer(mainSizer)
		self.SetEscapeId(wx.ID_CANCEL)

		for check in (self.appCheck, self.nvdaCheck, self.micCheck):
			check.Bind(wx.EVT_CHECKBOX, self.onChecksChanged)
		self.okButton.SetDefault()
		self.okButton.Bind(wx.EVT_BUTTON, self.onOk)
		self.browseButton.Bind(wx.EVT_BUTTON, self.onBrowse)
		self.openButton.Bind(wx.EVT_BUTTON, self.onOpenFolder)
		self.cancelButton.Bind(wx.EVT_BUTTON, self.onCancel)
		self.Bind(wx.EVT_CLOSE, self.onCancel)

		self.fillChoices()
		self.showSettings()
		self.Fit()
		self.CentreOnScreen()

	# ------------------------------------------------------------------ content

	def fillChoices(self):
		# Translators: First entry of the application list: the program that has the focus when recording starts.
		self.appValues = [(recorder.APP_FOCUSED, _("The application I am using when the recording starts")),
			# Translators: Entry of the application list: all the sound of the computer without NVDA.
			(recorder.APP_ALL, _("All applications (without NVDA)"))]
		try:
			for app in appAudio.listApps():
				self.appValues.append((app.exeName, app.label))
		except Exception:
			self.plugin.reportError(traceback.format_exc())
		saved = self.settings.appExe
		known = [value for value, _label in self.appValues]
		if saved and saved not in known and saved != recorder.APP_FOCUSED:
			self.appValues.append((saved, appAudio.stemOf(saved)))
		self.appChoice.Set([label for _value, label in self.appValues])
		# Translators: First entry of the microphone list: the one Windows uses.
		self.micChoice.Set([_("Windows default")])
		self.micDevices = []
		try:
			self.micDevices = appAudio.listDevices(appAudio.FLOW_CAPTURE)
			self.micChoice.Set([_("Windows default")] + [device.name for device in self.micDevices])
		except Exception:
			self.plugin.reportError(traceback.format_exc())

	def showSettings(self):
		settings = self.settings
		self.appCheck.SetValue(settings.useApp)
		self.nvdaCheck.SetValue(settings.useNvda)
		self.micCheck.SetValue(settings.useMic)
		index = 0
		for position, (value, _label) in enumerate(self.appValues):
			if value == settings.appExe:
				index = position
		self.appChoice.SetSelection(index)
		micIndex = 0
		for position, device in enumerate(self.micDevices):
			if device.id.lower() == (settings.micDevice or "").lower():
				micIndex = position + 1
		self.micChoice.SetSelection(micIndex)
		self.appGain.SetValue(settings.appGain)
		self.nvdaGain.SetValue(settings.nvdaGain)
		self.micGain.SetValue(settings.micGain)
		self.layoutChoice.SetSelection(recorder.LAYOUTS.index(settings.layout))
		self.bitrateChoice.SetSelection(recorder.BITRATES.index(settings.bitrate))
		self.folderText.SetValue(settings.folder)
		self.tonesCheck.SetValue(settings.tones)
		self.speakCheck.SetValue(settings.speak)
		self.updateEnabled()

	def getSettings(self):
		settings = recorder.RecordingSettings()
		settings.useApp = self.appCheck.IsChecked()
		settings.useNvda = self.nvdaCheck.IsChecked()
		settings.useMic = self.micCheck.IsChecked()
		index = self.appChoice.GetSelection()
		if index != wx.NOT_FOUND and index < len(self.appValues):
			settings.appExe = self.appValues[index][0]
		micIndex = self.micChoice.GetSelection()
		settings.micDevice = self.micDevices[micIndex - 1].id if micIndex > 0 else ""
		settings.appGain = self.appGain.GetValue()
		settings.nvdaGain = self.nvdaGain.GetValue()
		settings.micGain = self.micGain.GetValue()
		settings.layout = recorder.LAYOUTS[max(0, self.layoutChoice.GetSelection())]
		settings.bitrate = recorder.BITRATES[max(0, self.bitrateChoice.GetSelection())]
		settings.folder = self.folderText.GetValue().strip() or recorder.defaultFolder()
		settings.tones = self.tonesCheck.IsChecked()
		settings.speak = self.speakCheck.IsChecked()
		return settings

	def updateEnabled(self):
		self.appChoice.Enable(self.appCheck.IsChecked())
		self.appGain.Enable(self.appCheck.IsChecked())
		self.nvdaGain.Enable(self.nvdaCheck.IsChecked())
		self.micChoice.Enable(self.micCheck.IsChecked())
		self.micGain.Enable(self.micCheck.IsChecked())

	def refreshState(self):
		"""Nothing in this window depends on the recorder."""
		return

	# ------------------------------------------------------------------ events

	def onChecksChanged(self, evt):
		self.updateEnabled()

	def onOk(self, evt):
		settings = self.getSettings()
		if not settings.anySource():
			# Translators: Spoken when nothing is chosen to be recorded.
			ui.message(_("Choose at least one thing to record: an application, NVDA or the microphone."))
			return
		self.plugin.saveRecordingSettings(settings)
		# Translators: Spoken when the recording settings were saved.
		ui.message(_("Recording settings saved"))
		self.close()

	def onBrowse(self, evt):
		# Translators: Title of the window to choose the recordings folder.
		dialog = wx.DirDialog(self, _("Choose the recordings folder"), defaultPath=self.folderText.GetValue())
		try:
			if dialog.ShowModal() == wx.ID_OK:
				self.folderText.SetValue(dialog.GetPath())
		finally:
			dialog.Destroy()

	def onOpenFolder(self, evt):
		folder = self.folderText.GetValue().strip() or recorder.defaultFolder()
		try:
			os.makedirs(folder, exist_ok=True)
			os.startfile(folder)
		except OSError:
			# Translators: Spoken when the recordings folder cannot be opened.
			ui.message(_("The folder cannot be opened."))

	def onCancel(self, evt):
		self.close()

	def close(self):
		self.plugin.recordingDialogClosed()
		self.Destroy()
