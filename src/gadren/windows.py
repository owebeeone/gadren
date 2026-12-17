"""Use original FILETIME ticks and the same opened kernel object for action."""

from __future__ import annotations

import ctypes as c
import sys
from ctypes import wintypes as w

import psutil

if sys.platform != "win32":
    raise ImportError("Windows process inspection requires Windows")

kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.OpenProcess.restype = w.HANDLE
kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
kernel.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
kernel.CloseHandle.argtypes = [w.HANDLE]


class _ProcessEntry(c.Structure):
    """PROCESSENTRY32W from tlhelp32.h, including the pointer-sized heap ID."""

    _fields_ = [
        ("dwSize", w.DWORD),
        ("cntUsage", w.DWORD),
        ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", c.c_size_t),
        ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD),
        ("th32ParentProcessID", w.DWORD),
        ("pcPriClassBase", w.LONG),
        ("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * w.MAX_PATH),
    ]


kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
for _step in (kernel.Process32FirstW, kernel.Process32NextW):
    _step.argtypes = [w.HANDLE, c.POINTER(_ProcessEntry)]
    _step.restype = w.BOOL


def process_snapshot() -> dict[int, tuple[int, int]]:
    """Read parent IDs and thread counts in one system-wide enumeration."""
    handle = kernel.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        rows = {}
        entry = _ProcessEntry()
        entry.dwSize = c.sizeof(entry)
        if not kernel.Process32FirstW(handle, c.byref(entry)):
            raise c.WinError(c.get_last_error())
        while True:
            rows[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.cntThreads)
            if not kernel.Process32NextW(handle, c.byref(entry)):
                error = c.get_last_error()
                if error != 18:  # ERROR_NO_MORE_FILES
                    raise c.WinError(error)
                return rows
    finally:
        kernel.CloseHandle(handle)


def inspect_target(pid: int, *, terminate_birth: int | None = None) -> int:
    # PROCESS_QUERY_LIMITED_INFORMATION, plus PROCESS_TERMINATE on demand.
    access = 0x1000 if terminate_birth is None else 0x1001
    handle = kernel.OpenProcess(access, False, pid)
    if not handle:
        if c.get_last_error() == 87 and pid:
            raise psutil.NoSuchProcess(pid)
        raise psutil.AccessDenied(pid)
    try:
        created, exit_time, system, user = (w.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(
            handle, c.byref(created), c.byref(exit_time), c.byref(system), c.byref(user)
        ):
            raise psutil.AccessDenied(pid)
        birth = (created.dwHighDateTime << 32) | created.dwLowDateTime
        if terminate_birth is not None:
            if not birth or birth != terminate_birth:
                raise ValueError("stale process")
            if not kernel.TerminateProcess(handle, 1):
                raise c.WinError(c.get_last_error())
        return birth
    finally:
        kernel.CloseHandle(handle)
