"""Per-process traffic reported by one macOS nettop summary stream."""

from __future__ import annotations

import os
import select
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import msgspec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from ._types import NetworkSample
    from .model import Row

_COLUMNS = (b"packets_in", b"bytes_in", b"packets_out", b"bytes_out")
_FIELDS = (
    "network_packets_received",
    "network_bytes_received",
    "network_packets_sent",
    "network_bytes_sent",
)
_EMPTY = (None,) * len(_FIELDS)


def _parse(frame: bytes, now: float) -> NetworkSample:
    """Map columns by header. Read only the PID suffix of each process name."""
    lines = frame.splitlines()
    if not lines:
        return 0, {}
    columns = lines[0].rstrip(b",").split(b",")
    if (
        columns[:2] != [b"time", b""]
        or set(columns[2:]) != set(_COLUMNS)
        or len(columns) != 6
    ):
        return 0, {}
    order = [columns.index(k) - 2 for k in _COLUMNS]
    seen = set()
    counters: dict[int, tuple[int, ...]] = {}
    stamp = 0.0
    for line in lines[1:]:
        try:
            prefix, *fields = line.rstrip(b",").rsplit(b",", 4)
            clock, _, name = prefix.partition(b",")
            pid = int(name.rsplit(b".", 1)[1])
            if not stamp:
                local = datetime.fromtimestamp(now)
                when = datetime.strptime(clock.decode("ascii"), "%H:%M:%S.%f").time()
                date = datetime.combine(local.date(), when)
                if date > local + timedelta(hours=12):
                    date -= timedelta(days=1)
                stamp = date.timestamp()
            values = tuple(int(fields[i]) for i in order)
            if pid in seen or any(v < 0 or v >= 2**63 for v in values):
                counters.pop(pid, None)
            else:
                counters[pid] = values
            seen.add(pid)
        except (IndexError, ValueError, OverflowError):
            continue
    return stamp, counters


def merge(
    rows: dict[int, Row], previous: set[int], touched: set[int], network: NetworkSample
) -> set[int]:
    """Do not apply a delayed summary to a newer owner of a reused PID."""
    stamp, traffic = network
    active = set()
    for pid in previous | traffic.keys():
        row = rows.get(pid)
        if row is None:
            continue
        values: tuple[int | None, ...] = _EMPTY
        if pid in traffic and 0 < row.birth <= stamp * 1_000_000:
            values = traffic[pid]
            active.add(pid)
        if any(getattr(row, k) != v for k, v in zip(_FIELDS, values, strict=True)):
            rows[pid] = msgspec.structs.replace(
                row, **dict(zip(_FIELDS, values, strict=True))
            )
            touched.add(pid)
    return active


# On macOS nettop can spin on EOF from /dev/null. Keep an idle pipe on
# stdin. A separate, blocking reader owns the child so even a killed SSH
# collector closes the pipe and causes nettop to be reaped. No interpolated
# arguments or shell evaluation of process names or network data.
_GUARD = """
exec 3<&0
"$@" <&3 &
worker=$!
trap 'kill "$worker" 2>/dev/null; wait "$worker"; exit' HUP INT TERM
read -r input
kill "$worker" 2>/dev/null
wait "$worker"
"""


@contextmanager
def counters(interval_ms: int) -> Iterator[Callable[[], NetworkSample]]:
    # A pipe can buffer multiple reports. A private terminal makes nettop
    # flush each row. Only process summaries are requested, never addresses.
    if sys.platform != "darwin":
        yield lambda: (0, {})
        return
    interval = max(1, interval_ms // 1000)
    command = [
        "/usr/bin/nettop",
        "-nxP",
        "-L",
        "0",
        "-s",
        str(interval),
        "-J",
        "time,packets_in,bytes_in,packets_out,bytes_out",
    ]
    try:
        master: int | None
        master, slave = os.openpty()
    except OSError:
        yield lambda: (0, {})
        return
    try:
        try:
            proc = subprocess.Popen(
                ["/bin/sh", "-c", _GUARD, "gadren-network", *command],
                stdin=subprocess.PIPE,
                start_new_session=True,
                stdout=slave,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            proc = None
        finally:
            os.close(slave)
        if proc is None:
            yield lambda: (0, {})
            return
        last: NetworkSample = (0, {})
        first = True

        def read() -> NetworkSample:
            nonlocal last, first
            assert master is not None
            if proc.poll() is not None:
                return 0, {}
            # Bound both the first report wait and the drain of a busy feed.
            wait = 0.08 if first else 0
            first = False
            deadline = time.monotonic() + wait + 0.02
            data = bytearray()
            try:
                while len(data) < 4 * 1024 * 1024 and time.monotonic() < deadline:
                    if not select.select([master], [], [], wait)[0]:
                        break
                    chunk = os.read(master, 65536)
                    if not chunk:
                        return 0, {}
                    data.extend(chunk)
                    wait = 0.002
            except (OSError, ValueError):
                return 0, {}
            now = time.time()
            if data and data.endswith(b"\n"):
                pos = data.rfind(b"\ntime,,")
                frame = bytes(data[pos + 1 :])
                if frame.startswith(b"time,,"):
                    last = _parse(frame, now)
            return last if 0 <= now - last[0] <= interval + 0.5 else (0, {})

        try:
            yield read
        finally:
            # An unread report can block terminal teardown until the master
            # closes. Close it before waiting for the producer to exit.
            os.close(master)
            master = None
            assert proc.stdin is not None
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=1)
    finally:
        if master is not None:
            os.close(master)
