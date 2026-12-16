"""Local actions require a live selection and an OS-bound target."""

from __future__ import annotations

import os
import signal
import sys

import psutil

from .collector import boot_id, process_birth
from .store import View


def act(
    view: View, pid: int, birth: int, *, force: bool = False, confirmed: bool = False
) -> int | None:
    if (
        not view.live()
        or view.sample is None
        or view.machine.host
        or not birth
        or pid <= 1
        or pid == os.getpid()
        or view.boot != boot_id()
        or confirmed is not True
    ):
        raise ValueError("unverified action")
    row = view.sample.rows.get(pid)
    if row is None or row.birth != birth:
        raise ValueError("stale process")
    if sys.platform == "win32":
        if not force:
            raise NotImplementedError("no generic graceful exit")
        from .windows import inspect_target

        return inspect_target(pid, terminate_birth=birth)
    sig = signal.SIGKILL if force else signal.SIGTERM
    if sys.platform == "darwin":
        from . import _darwin

        _darwin.signal_target(pid, birth, sig)
    elif hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
        handle = os.pidfd_open(pid)
        try:
            if process_birth(psutil.Process(pid)) != birth:
                raise ValueError("stale process")
            signal.pidfd_send_signal(handle, sig)
        finally:
            os.close(handle)
    else:
        raise NotImplementedError("no identity-bound control")
    return None
