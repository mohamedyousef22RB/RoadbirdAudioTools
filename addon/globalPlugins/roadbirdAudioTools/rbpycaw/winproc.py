# -*- coding: utf-8 -*-
"""Tiny replacement for the part of psutil that this add-on needs.

The old add-on shipped a 32-bit psutil (_psutil_windows.pyd). NVDA 2026.1 is
a 64-bit program running Python 3.13 64-bit, and a 64-bit Python can not load
a 32-bit .pyd, so the add-on crashed at import time.

This module only uses ctypes and the Windows API, so it contains no binary
file at all and works in both 32-bit and 64-bit NVDA.
It offers only what pycaw needs: Process(pid).name() and NoSuchProcess.
"""

import ctypes
import os
from ctypes import wintypes


class NoSuchProcess(Exception):
	"""Raised when the process id does not exist (or its name can not be read)."""


class AccessDenied(Exception):
	"""Kept for API similarity with psutil."""


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TH32CS_SNAPPROCESS = 0x00000002
_ERROR_INVALID_PARAMETER = 87
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenProcess.restype = ctypes.c_void_p

_kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.QueryFullProcessImageNameW.argtypes = (
	ctypes.c_void_p,
	wintypes.DWORD,
	wintypes.LPWSTR,
	ctypes.POINTER(wintypes.DWORD),
)
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL


class _PROCESSENTRY32W(ctypes.Structure):
	_fields_ = [
		("dwSize", wintypes.DWORD),
		("cntUsage", wintypes.DWORD),
		("th32ProcessID", wintypes.DWORD),
		("th32DefaultHeapID", ctypes.c_size_t),  # ULONG_PTR: 4 bytes on x86, 8 on x64
		("th32ModuleID", wintypes.DWORD),
		("cntThreads", wintypes.DWORD),
		("th32ParentProcessID", wintypes.DWORD),
		("pcPriClassBase", wintypes.LONG),
		("dwFlags", wintypes.DWORD),
		("szExeFile", wintypes.WCHAR * 260),
	]


_kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
_kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p

_kernel32.Process32FirstW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W))
_kernel32.Process32FirstW.restype = wintypes.BOOL

_kernel32.Process32NextW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W))
_kernel32.Process32NextW.restype = wintypes.BOOL


def _nameFromSnapshot(pid):
	"""Fallback used when OpenProcess is refused (protected/system processes)."""
	snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
	if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
		return None
	try:
		entry = _PROCESSENTRY32W()
		entry.dwSize = ctypes.sizeof(entry)
		found = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
		while found:
			if entry.th32ProcessID == pid:
				return entry.szExeFile
			found = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
	finally:
		_kernel32.CloseHandle(snapshot)
	return None


def iterProcessesEx():
	"""Yields (pid, exe file name, parent pid) for every running process."""
	snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
	if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
		return
	try:
		entry = _PROCESSENTRY32W()
		entry.dwSize = ctypes.sizeof(entry)
		found = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
		while found:
			yield entry.th32ProcessID, entry.szExeFile, entry.th32ParentProcessID
			found = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
	finally:
		_kernel32.CloseHandle(snapshot)


def iterProcesses():
	"""Yields (pid, exe file name) for every running process."""
	for pid, exeName, parentPid in iterProcessesEx():
		yield pid, exeName


def _resolveName(pid):
	handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
	if handle:
		try:
			size = wintypes.DWORD(1024)
			buffer = ctypes.create_unicode_buffer(1024)
			if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
				return os.path.basename(buffer.value)
		finally:
			_kernel32.CloseHandle(handle)
	elif ctypes.get_last_error() == _ERROR_INVALID_PARAMETER:
		# Windows says this pid does not exist.
		raise NoSuchProcess(pid)
	name = _nameFromSnapshot(pid)
	if name:
		return name
	raise NoSuchProcess(pid)


class Process(object):
	"""Same usage as psutil.Process(pid).name() for the needs of pycaw."""

	def __init__(self, pid=None):
		if pid is None:
			pid = os.getpid()
		self.pid = int(pid)
		self._name = _resolveName(self.pid)

	def name(self):
		return self._name

	def __repr__(self):
		return "Process(pid=%d, name=%r)" % (self.pid, self._name)
