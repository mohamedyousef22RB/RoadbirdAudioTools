# -*- coding: utf-8 -*-
# Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
# Roadbird Audio Tools - per application audio devices and microphone mute.
#
# Two features live here:
#
# 1. Choosing the output (speakers) and input (microphone) device of one
#    application, the same thing the "App volume and device preferences" page
#    of Windows does. Windows has no public API for this. It uses the internal
#    WinRT class "Windows.Media.Internal.AudioPolicyConfig", which is also what
#    EarTrumpet and SoundSwitch use. The layout of that interface below was
#    checked against SoundSwitch's source (Windows 10 21H2 / Windows 11 and up).
#
# 2. Muting the microphone for one application only, by muting that
#    application's *capture* audio session.
#
# Everything here must run on NVDA's main thread (COM objects are created and
# used there).

import ctypes
import os
import sys
from ctypes import wintypes

import comtypes
from comtypes import CLSCTX_ALL

# The bundled pycaw copy imports itself by its top level name, so the add-on
# folder must be on sys.path while it is imported (it is a no-op afterwards).
_addonDir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(_addonDir)
try:
	from rbpycaw import utils as _pcu
	from rbpycaw import winproc as _winproc
finally:
	if _addonDir in sys.path:
		sys.path.remove(_addonDir)

# EDataFlow
FLOW_RENDER = 0
FLOW_CAPTURE = 1
# ERole
ROLE_CONSOLE = 0
ROLE_MULTIMEDIA = 1
ROLE_COMMUNICATIONS = 2
_ALL_ROLES = (ROLE_CONSOLE, ROLE_MULTIMEDIA, ROLE_COMMUNICATIONS)

# First Windows build that uses the "21H2 / Windows 11" layout of the interface.
_MIN_SUPPORTED_BUILD = 21390

_CLASS_NAME = "Windows.Media.Internal.AudioPolicyConfig"
_IID_POLICY_CONFIG_21H2 = comtypes.GUID("{ab3d4648-e242-459f-b02f-541c70306324}")

# Device id wrapping used by the policy API (see SoundSwitch ExtendedPolicyClient).
_MMDEVAPI_TOKEN = "\\\\?\\SWD#MMDEVAPI#"
_SUFFIX_RENDER = "#{e6327cad-dcec-4949-ae8a-991e976a79d2}"
_SUFFIX_CAPTURE = "#{2eef81be-33fa-4800-9670-1cd474972c3f}"

# Slots of the interface table. 0-2 IUnknown, 3-5 IInspectable, then 19 methods
# that are not needed here, then the three that are.
_VT_RELEASE = 2
_VT_SET_PERSISTED = 25
_VT_GET_PERSISTED = 26


def stemOf(name):
	"""'chrome.exe' -> 'chrome' (only a trailing .exe is removed, 'a.b' stays as it is)."""
	name = name or ""
	if name.lower().endswith(".exe"):
		name = name[:-4]
	return name


class AppAudioError(Exception):
	"""Raised with a human readable message when something cannot be done."""


_combase = ctypes.WinDLL("combase", use_last_error=True)
_combase.WindowsCreateString.argtypes = (wintypes.LPCWSTR, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))
_combase.WindowsCreateString.restype = ctypes.c_long
_combase.WindowsDeleteString.argtypes = (ctypes.c_void_p,)
_combase.WindowsDeleteString.restype = ctypes.c_long
_combase.WindowsGetStringRawBuffer.argtypes = (ctypes.c_void_p, ctypes.POINTER(wintypes.UINT))
_combase.WindowsGetStringRawBuffer.restype = ctypes.c_void_p
_combase.RoGetActivationFactory.argtypes = (
	ctypes.c_void_p,
	ctypes.POINTER(comtypes.GUID),
	ctypes.POINTER(ctypes.c_void_p),
)
_combase.RoGetActivationFactory.restype = ctypes.c_long

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = (_EnumWindowsProc, wintypes.LPARAM)
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = (wintypes.HWND,)
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD

# Programs that have windows but are part of Windows itself or of NVDA: not worth listing.
_HIDDEN_EXES = frozenset((
	"explorer.exe", "nvda.exe", "applicationframehost.exe", "textinputhost.exe",
	"searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
	"systemsettings.exe", "lockapp.exe", "dwm.exe", "widgets.exe", "taskmgr.exe",
))


def _hex(hr):
	return "0x%08X" % (hr & 0xFFFFFFFF)


def _makeHString(text):
	handle = ctypes.c_void_p(None)
	hr = _combase.WindowsCreateString(text, len(text), ctypes.byref(handle))
	if hr < 0:
		raise AppAudioError("WindowsCreateString failed (%s)" % _hex(hr))
	return handle


def _readHString(handle):
	if not handle or not handle.value:
		return ""
	length = wintypes.UINT(0)
	buffer = _combase.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
	if not buffer:
		return ""
	return ctypes.wstring_at(buffer, length.value)


class _PolicyConfig(object):
	"""Thin wrapper over the (undocumented) audio policy config factory."""

	def __init__(self):
		build = getattr(sys.getwindowsversion(), "build", 0)
		if build < _MIN_SUPPORTED_BUILD:
			raise AppAudioError(
				"Choosing devices per application needs Windows 10 21H2 or Windows 11 "
				"(this is build %d)." % build
			)
		className = _makeHString(_CLASS_NAME)
		pointer = ctypes.c_void_p(None)
		try:
			hr = _combase.RoGetActivationFactory(
				className, ctypes.byref(_IID_POLICY_CONFIG_21H2), ctypes.byref(pointer)
			)
		finally:
			_combase.WindowsDeleteString(className)
		if hr < 0 or not pointer.value:
			raise AppAudioError(
				"Windows did not give access to the per application audio settings (%s). "
				"This Windows version probably changed the internal interface." % _hex(hr)
			)
		self._pointer = pointer
		table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
		prototype = ctypes.WINFUNCTYPE(
			ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_void_p
		)
		self._set = prototype(table[_VT_SET_PERSISTED])
		prototypeGet = ctypes.WINFUNCTYPE(
			ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.c_int, ctypes.c_int,
			ctypes.POINTER(ctypes.c_void_p)
		)
		self._get = prototypeGet(table[_VT_GET_PERSISTED])
		self._release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[_VT_RELEASE])

	def close(self):
		if self._pointer and self._pointer.value:
			try:
				self._release(self._pointer)
			except Exception:
				pass
			self._pointer = ctypes.c_void_p(None)

	def setEndpoint(self, pid, flow, role, wrappedId):
		"""wrappedId of None or '' removes the choice (the app follows the system default)."""
		handle = _makeHString(wrappedId) if wrappedId else ctypes.c_void_p(None)
		try:
			hr = self._set(self._pointer, pid, flow, role, handle)
		finally:
			if handle.value:
				_combase.WindowsDeleteString(handle)
		if hr < 0:
			raise AppAudioError("SetPersistedDefaultAudioEndpoint failed (%s)" % _hex(hr))

	def getEndpoint(self, pid, flow, role):
		handle = ctypes.c_void_p(None)
		hr = self._get(self._pointer, pid, flow, role, ctypes.byref(handle))
		if hr < 0:
			raise AppAudioError("GetPersistedDefaultAudioEndpoint failed (%s)" % _hex(hr))
		try:
			return _readHString(handle)
		finally:
			if handle.value:
				_combase.WindowsDeleteString(handle)


_policy = None


def _getPolicy():
	global _policy
	if _policy is None:
		_policy = _PolicyConfig()
	return _policy


def terminate():
	"""Releases what was kept alive. Called when the add-on is unloaded."""
	global _policy
	if _policy is not None:
		_policy.close()
		_policy = None


def _wrapId(endpointId, flow):
	suffix = _SUFFIX_RENDER if flow == FLOW_RENDER else _SUFFIX_CAPTURE
	return "%s%s%s" % (_MMDEVAPI_TOKEN, endpointId, suffix)


def _unwrapId(value):
	if not value:
		return ""
	if value.startswith(_MMDEVAPI_TOKEN):
		value = value[len(_MMDEVAPI_TOKEN):]
	for suffix in (_SUFFIX_RENDER, _SUFFIX_CAPTURE):
		if value.endswith(suffix):
			value = value[:-len(suffix)]
	return value


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

class Device(object):
	def __init__(self, id, name, flow, com):
		self.id = id
		self.name = name
		self.flow = flow
		self.com = com  # the IMMDevice

	def __repr__(self):
		return "Device(%r, %r)" % (self.name, self.id)


def _endpoints(flow):
	"""Yields the active IMMDevice objects of one direction."""
	enumerator = _pcu.AudioUtilities.GetDeviceEnumerator()
	collection = enumerator.EnumAudioEndpoints(flow, _pcu.DEVICE_STATE.ACTIVE.value)
	for index in range(collection.GetCount()):
		device = collection.Item(index)
		if device is not None:
			yield device


def listDevices(flow):
	"""Active output (FLOW_RENDER) or input (FLOW_CAPTURE) devices, with readable names."""
	result = []
	for com in _endpoints(flow):
		endpointId = com.GetId()
		name = None
		try:
			name = _pcu.AudioUtilities.CreateDevice(com).FriendlyName
		except Exception:
			name = None
		result.append(Device(endpointId, name or endpointId, flow, com))
	return result


# ---------------------------------------------------------------------------
# Applications that currently have an audio session
# ---------------------------------------------------------------------------

class AppEntry(object):
	"""One program (grouped by executable name) that uses audio."""

	def __init__(self, exeName, usingAudio=True):
		self.exeName = exeName
		self.name = stemOf(exeName)
		self.usingAudio = usingAudio
		self.pids = set()
		self.renderPids = set()
		self.capturePids = set()

	@property
	def label(self):
		"""Text shown in lists. Programs that are open but silent say so."""
		if self.usingAudio:
			return self.name
		return "%s (not using audio now)" % self.name

	@property
	def key(self):
		return self.exeName.lower()

	def __repr__(self):
		return "AppEntry(%r, pids=%r)" % (self.exeName, sorted(self.pids))


def _sessions(flow):
	"""Yields (IAudioSessionControl2) for every session on every active device of one direction."""
	for device in _endpoints(flow):
		try:
			iface = device.Activate(_pcu.IAudioSessionManager2._iid_, CLSCTX_ALL, None)
			manager = iface.QueryInterface(_pcu.IAudioSessionManager2)
			sessionEnumerator = manager.GetSessionEnumerator()
			count = sessionEnumerator.GetCount()
		except Exception:
			continue
		for index in range(count):
			try:
				control = sessionEnumerator.GetSession(index)
				if control is None:
					continue
				control2 = control.QueryInterface(_pcu.IAudioSessionControl2)
				if control2 is None:
					continue
				yield control2
			except Exception:
				continue


def _processName(pid):
	try:
		return _winproc.Process(pid).name()
	except Exception:
		return None


def _visibleWindowPids():
	"""Process ids that own at least one visible window with a title."""
	pids = set()

	def callback(hwnd, lparam):
		try:
			if _user32.IsWindowVisible(hwnd) and _user32.GetWindowTextLengthW(hwnd) > 0:
				pid = wintypes.DWORD(0)
				_user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
				if pid.value:
					pids.add(pid.value)
		except Exception:
			pass
		return True

	procedure = _EnumWindowsProc(callback)
	_user32.EnumWindows(procedure, 0)
	return pids


def listApps(includeIdle=True):
	"""Programs that play or record sound right now, then (optionally) the other open programs.

	Windows only knows a program as an "audio application" once it has opened an audio
	stream, which a browser, for example, does only while it plays a sound. The other
	open programs are added from the list of windows, so a device can be chosen for them
	before they make any sound."""
	apps = {}
	for flow in (FLOW_RENDER, FLOW_CAPTURE):
		for control in _sessions(flow):
			try:
				if control.IsSystemSoundsSession() == 0:  # S_OK means it IS the system sounds session
					continue
				state = control.GetState()
				if state == 2:  # AudioSessionStateExpired
					continue
				pid = control.GetProcessId()
			except Exception:
				continue
			if not pid:
				continue
			exeName = _processName(pid)
			if not exeName:
				continue
			entry = apps.get(exeName.lower())
			if entry is None:
				entry = apps[exeName.lower()] = AppEntry(exeName)
			entry.pids.add(pid)
			(entry.renderPids if flow == FLOW_RENDER else entry.capturePids).add(pid)

	pidsByExe = {}
	try:
		for pid, exeName in _winproc.iterProcesses():
			pidsByExe.setdefault(exeName.lower(), (exeName, set()))[1].add(pid)
	except Exception:
		pidsByExe = {}
	# An application can have many processes (a browser has one per tab and an audio one).
	# The device choice is applied to all of them.
	for key, entry in apps.items():
		if key in pidsByExe:
			entry.pids |= pidsByExe[key][1]

	if includeIdle:
		try:
			windowed = _visibleWindowPids()
		except Exception:
			windowed = set()
		for key, (exeName, pids) in pidsByExe.items():
			if key in apps or key in _HIDDEN_EXES:
				continue
			if not (pids & windowed):
				continue
			entry = apps[key] = AppEntry(exeName, usingAudio=False)
			entry.pids = set(pids)
	return sorted(apps.values(), key=lambda entry: (not entry.usingAudio, entry.name.lower()))


def findAppByExeName(exeName, includeIdle=False):
	"""Finds an entry from a name like 'chrome' or 'chrome.exe' (case insensitive)."""
	if not exeName:
		return None
	wanted = stemOf(exeName).lower()
	for entry in listApps(includeIdle=includeIdle):
		if stemOf(entry.exeName).lower() == wanted:
			return entry
	return None


def rootPidsOf(app, limit=4):
	"""Processes of an application whose parent is not part of the application: the tops of its
	process trees. Recording the sound of a process tree needs the top one (for a browser, the
	main process, which owns the child process that actually makes the sound)."""
	pids = set(app.pids)
	parents = {}
	try:
		for pid, exeName, parentPid in _winproc.iterProcessesEx():
			if pid in pids:
				parents[pid] = parentPid
	except Exception:
		return sorted(pids)[:limit]
	roots = sorted(pid for pid in pids if parents.get(pid) not in pids)
	return (roots or sorted(pids))[:limit]


# ---------------------------------------------------------------------------
# Per application devices
# ---------------------------------------------------------------------------

def getAppDeviceId(app, flow):
	"""Id of the device chosen for this app, or '' when it follows the system default."""
	policy = _getPolicy()
	pids = app.renderPids if flow == FLOW_RENDER else app.capturePids
	for pid in sorted(pids) or sorted(app.pids):
		try:
			value = policy.getEndpoint(pid, flow, ROLE_MULTIMEDIA)
		except AppAudioError:
			continue
		return _unwrapId(value)
	return ""


def setAppDevice(app, flow, endpointId):
	"""Sends the app's output or input to a device. endpointId '' means: follow the system default."""
	policy = _getPolicy()
	wrapped = _wrapId(endpointId, flow) if endpointId else None
	done = 0
	lastError = None
	for pid in sorted(app.pids):
		try:
			for role in _ALL_ROLES:
				policy.setEndpoint(pid, flow, role, wrapped)
			done += 1
		except AppAudioError as error:
			lastError = error
	if not done and lastError is not None:
		raise lastError
	return done


# ---------------------------------------------------------------------------
# Microphone mute for one application
# ---------------------------------------------------------------------------

def _captureSessionsOf(exeName):
	wanted = stemOf(exeName).lower()
	for control in _sessions(FLOW_CAPTURE):
		try:
			pid = control.GetProcessId()
			if not pid:
				continue
			name = _processName(pid)
			if name and stemOf(name).lower() == wanted:
				yield control
		except Exception:
			continue


def setMicMute(exeName, mute):
	"""Mutes or unmutes the capture sessions of one program. Returns how many sessions were found."""
	found = 0
	for control in _captureSessionsOf(exeName):
		try:
			volume = control.QueryInterface(_pcu.ISimpleAudioVolume)
			if bool(volume.GetMute()) != bool(mute):
				volume.SetMute(1 if mute else 0, None)
			found += 1
		except Exception:
			continue
	return found


def getMicMute(exeName):
	"""True if every capture session of the program is muted, False if some is not, None if it has none."""
	states = []
	for control in _captureSessionsOf(exeName):
		try:
			volume = control.QueryInterface(_pcu.ISimpleAudioVolume)
			states.append(bool(volume.GetMute()))
		except Exception:
			continue
	if not states:
		return None
	return all(states)
