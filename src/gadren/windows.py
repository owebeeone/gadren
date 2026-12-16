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
