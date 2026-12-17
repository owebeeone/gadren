"""Built-in capture adapters. No desktop session or private key needed."""

from __future__ import annotations

import hashlib
import os
import sys
import time
import uuid
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

import msgspec
import psutil

from .model import (
    LINUX_BOOT_TICK,
    Batch,
    NamespaceTraffic,
    Row,
    Snapshot,
    SystemIO,
    reduce_batch,
)
from .protection import protect

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from ._types import NetworkSample, ProcessDetails


def system_io() -> SystemIO:
    # System counters have a different scope to the optional per-process
    # counters. Preserve partial availability and detect resets ourselves.
    values = {}
    for read, fields in (
        (
            psutil.disk_io_counters,
            {"disk_read_bytes": "read_bytes", "disk_written_bytes": "write_bytes"},
        ),
        (
            psutil.net_io_counters,
            {
                "network_bytes_received": "bytes_recv",
                "network_bytes_sent": "bytes_sent",
                "network_packets_received": "packets_recv",
                "network_packets_sent": "packets_sent",
            },
        ),
    ):
        try:
            counters = read(nowrap=False)
        except (OSError, NotImplementedError, psutil.Error):
            continue
        for key, attr in fields.items():
            value = getattr(counters, attr, None)
            if value is not None and value >= 0:
                values[key] = value
    return SystemIO(**values)


def boot_id() -> str:
    if sys.platform == "darwin":
        from . import _darwin

        return _darwin.boot_id()
    if sys.platform.startswith("linux"):
        from pathlib import Path

        return (
            Path(os.sep, "proc", "sys", "kernel", "random", "boot_id")
            .read_text()
            .strip()
        )
    return str(round(psutil.boot_time()))


def _linux_stat(pid: int) -> list[bytes]:
    from pathlib import Path

    # The process name can itself contain spaces and closing parentheses.
    data = Path(os.sep, "proc", str(pid), "stat").read_bytes()
    return data.rsplit(b")", 1)[1].split()


def _linux_birth(raw: bytes) -> int:
    ticks = int(raw)
    if not 0 <= ticks < LINUX_BOOT_TICK:
        raise ValueError("invalid process start tick")
    return ticks if ticks else LINUX_BOOT_TICK


def process_birth(p: psutil.Process) -> int:
    if sys.platform == "win32":
        from .windows import inspect_target

        return inspect_target(p.pid)
    if sys.platform.startswith("linux"):
        # Kernel start ticks avoid round-tripping high precision via a float.
        return _linux_birth(_linux_stat(p.pid)[19])
    return round(p.create_time() * 1_000_000)


@lru_cache(maxsize=1024)
def _username(uid: int) -> str | None:
    # Resolve accounts on the source host, including when collecting over SSH.
    if sys.platform == "win32":
        return None
    import pwd

    try:
        return pwd.getpwuid(uid).pw_name
    except (KeyError, OSError, OverflowError):
        return None


def _windows_readings() -> Iterator[RawReading]:
    from .windows import inspect_target, process_snapshot

    # Bracket the shared snapshot and the individual reads with creation times.
    # A reused PID must never inherit its predecessor's parent or thread count.
    births = {}
    for pid in psutil.pids():
        try:
            births[pid] = inspect_target(pid)
        except psutil.AccessDenied:
            births[pid] = 0
        except psutil.NoSuchProcess:
            continue
    for pid, (ppid, threads) in process_snapshot().items():
        birth = births.get(pid)
        if birth is None:
            continue  # Started during the sweep. Pick it up next time.
        try:
            if not birth:
                raise psutil.AccessDenied(pid)
            info = psutil.Process(pid).as_dict(
                attrs=["name", "cpu_times", "memory_info", "username"]
            )
            if inspect_target(pid) != birth:
                raise psutil.AccessDenied(pid)
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, PermissionError):
            yield (pid, 0, -1, -1, -1, b"Restricted", None)
            continue
        cpu = info["cpu_times"]
        memory = info["memory_info"]
        yield Reading(
            pid,
            birth,
            round((cpu.user + cpu.system) * 1e9) if cpu else -1,
            memory.rss if memory else -1,
            threads,
            (info["name"] or "Restricted").encode(errors="replace"),
            username=info["username"],
            ppid=ppid,
        )


def portable() -> Iterator[RawReading]:
    """psutil's platform extensions provide counters on Linux and Windows."""
    if sys.platform == "win32":
        yield from _windows_readings()
        return
    attrs = ["name", "cpu_times", "memory_info", "num_threads", "uids"]
    linux = sys.platform.startswith("linux")
    if not linux:
        attrs.append("ppid")
    if linux and hasattr(psutil.Process, "io_counters"):
        attrs.append("io_counters")
    for pid in psutil.pids():
        try:
            p = psutil.Process(pid)
            if linux:
                stat = _linux_stat(pid)
                birth, ppid, pgid = _linux_birth(stat[19]), int(stat[1]), int(stat[2])
            else:
                birth = process_birth(p)
                pgid = None
            info = p.as_dict(attrs=attrs)
            io = info.get("io_counters")
            netns = None
            if linux:
                from .linux_network import namespace

                netns = namespace(pid)
            else:
                ppid = info["ppid"]
            if birth != process_birth(psutil.Process(pid)):
                raise psutil.AccessDenied(pid)
            cpu = info["cpu_times"]
            memory = info["memory_info"]
            yield (
                pid,
                birth,
                round((cpu.user + cpu.system) * 1e9) if cpu else -1,
                memory.rss if memory else -1,
                info["num_threads"] or -1,
                (info["name"] or "Restricted").encode(errors="replace"),
                getattr(memory, "shared", None),
                getattr(info.get("uids"), "effective", None),
                None,
                None,
                info.get("username"),
                getattr(io, "read_bytes", None),
                getattr(io, "write_bytes", None),
                netns,
                ppid,
                pgid,
            )
        except (psutil.NoSuchProcess, FileNotFoundError):
            continue
        except (psutil.AccessDenied, PermissionError):
            yield (pid, 0, -1, -1, -1, b"Restricted", None)


def sweep() -> Iterable[RawReading]:
    if sys.platform == "darwin":
        from . import _darwin

        return _darwin.sample(None, -1)[1]
    return portable()


def read_fields(pid: int, birth: int) -> ProcessDetails:
    p = psutil.Process(pid)
    if process_birth(p) != birth:
        raise psutil.NoSuchProcess(pid)
    fields = {}
    for label, fn in (
        ("path", p.exe),
        ("arguments", p.cmdline),
        ("environment", getattr(p, "environ", lambda: None)),
    ):
        try:
            fields[label] = fn()
        except (psutil.AccessDenied, NotImplementedError, UnicodeError):
            fields[label] = None
    if process_birth(psutil.Process(pid)) != birth:
        raise psutil.NoSuchProcess(pid)
    return fields


class Reading(NamedTuple):
    """Field order shared with the macOS extension and portable adapter."""

    pid: int
    birth: int
    used: int
    rss: int
    threads: int
    raw: bytes
    shared: int | None = None
    uid: int | None = None
    kind: str | None = None
    wakeups: int | None = None
    username: str | None = None
    read_bytes: int | None = None
    written_bytes: int | None = None
    netns: str | None = None
    ppid: int | None = None
    pgid: int | None = None


type Metadata = tuple[str, bytes, bytes | None]
# Adapters can omit the optional counters for restricted processes.
type BasicReading = tuple[int, int, int, int, int, bytes]
type FullReading = tuple[
    *BasicReading,
    int | None,
    int | None,
    str | None,
    int | None,
    str | None,
    int | None,
    int | None,
    str | None,
    int | None,
    int | None,
]
type RawReading = BasicReading | tuple[*BasicReading, int | None] | FullReading


class Baseline(NamedTuple):
    birth: int
    used: int
    details: Metadata
    name: str


class Sampler:
    def __init__(
        self,
        key: bytes = b"",
        *,
        adapter: Callable[[], Iterable[RawReading]] = sweep,
        details: Callable[[int, int], ProcessDetails] = read_fields,
    ) -> None:
        self.epoch = uuid.uuid4().hex
        self.boot = boot_id()
        self.key = key
        self.adapter = adapter
        self.details = details
        self.previous: dict[int, Baseline] = {}
        self.inventory: object | None = None
        self.network_pids: set[int] = set()
        self.rows: dict[int, Row] = {}
        self.touched: set[int] | None = None
        self.seq = 0
        self.last = 0
        self.native: object | None = None
        self._view: Snapshot | None = None
        if sys.platform in ("linux", "win32") and adapter is sweep:
            from . import _capture

            self.native = _capture.create(self.epoch)
        else:
            psutil.cpu_percent()
            psutil.cpu_percent(percpu=True)

    def _metadata(self, pid: int, birth: int, prior: Metadata | None) -> Metadata:
        if not self.key or not birth:
            return ("unavailable", b"", None)
        if prior and self.seq % 120 != pid % 120:
            return prior
        try:
            fields = self.details(pid, birth)
            if not any(x is not None for x in fields.values()):
                return ("denied", b"", None)
            digest = hashlib.blake2s(msgspec.msgpack.encode(fields)).digest()
            if prior and prior[2] == digest:
                return prior
            return (
                "protected",
                protect(self.key, self.boot, pid, birth, fields),
                digest,
            )
        except OverflowError:
            return ("oversized", b"", None)
        except (psutil.Error, OSError, ValueError, UnicodeError):
            return ("denied", b"", None)

    def native_batch(self) -> Batch:
        from . import _capture, protocol

        batch = protocol.decode_batch(_capture.sample(self.native))
        self.seq = batch.seq + 1
        return batch

    def _snapshot(self) -> Snapshot:
        self._view = reduce_batch(self._view, self.native_batch())
        if not self.key:
            return self._view
        # Keep plaintext and the encryption key out of the native metrics stream.
        rows = self._view.rows.copy()
        current = {}
        for pid, row in rows.items():
            old = self.previous.get(pid)
            prior = (
                old.details
                if old and (old.birth, old.name) == (row.birth, row.name)
                else None
            )
            details = self._metadata(pid, row.birth, prior)
            current[pid] = Baseline(row.birth, -1, details, row.name)
            if details[0] != row.detail:
                rows[pid] = msgspec.structs.replace(
                    row, detail=details[0], sealed=details[1]
                )
        self.previous = current
        return msgspec.structs.replace(self._view, rows=rows)

    def sample(self, network: NetworkSample | None = None) -> Snapshot:
        if self.native is not None:
            return self._snapshot()
        now = time.monotonic_ns()
        wall = time.time_ns()
        native = sys.platform == "darwin" and self.adapter is sweep
        inventory = None
        readings: Iterable[RawReading]
        if native:
            from . import _darwin

            inventory, readings, gone = _darwin.sample(
                self.inventory, self.seq % 120 if self.key else -1
            )
            current = self.previous.copy()
            rows = self.rows.copy()
            for pid in gone:
                del rows[pid]
                del current[pid]
        else:
            readings = self.adapter()
            current = {}
            rows = {}
        namespaces = {}
        for reading in readings:
            (
                pid,
                birth,
                used,
                rss,
                threads,
                raw,
                shared,
                uid,
                kind,
                wakeups,
                username,
                read,
                written,
                netns,
                ppid,
                pgid,
            ) = Reading(*reading)
            if not native and pid in rows:
                raise ValueError("ambiguous inventory")
            prev = self.previous.get(pid)
            if not birth or (prev and prev.birth != birth):
                prev = None
            cpu = None
            if prev and used >= prev.used >= 0 and now > self.last:
                cpu = round((used - prev.used) * 1000 / (now - self.last)) / 10
            name = raw.decode(errors="replace")
            details = self._metadata(
                pid, birth, prev.details if prev and prev.name == name else None
            )
            if netns is not None and netns not in namespaces:
                from .linux_network import read_totals

                counters = read_totals(pid, netns)
                if counters is not None:
                    namespaces[netns] = NamespaceTraffic(*counters)
            rows[pid] = Row(
                pid,
                birth,
                name,
                cpu,
                rss if rss >= 0 else None,
                shared,
                threads if threads >= 0 else None,
                details[0],
                details[1],
                kind=kind,
                netns=netns,
                ppid=ppid,
                pgid=pgid,
                uid=uid,
                username=_username(uid) if uid is not None else username,
                idle_wakeups=wakeups if wakeups is not None and wakeups >= 0 else None,
                disk_read_bytes=read if read is not None and read >= 0 else None,
                disk_written_bytes=written
                if written is not None and written >= 0
                else None,
            )
            current[pid] = Baseline(
                birth,
                used,
                details,
                name,
            )
        touched = {r[0] for r in readings} | set(gone) if native else None
        if touched is not None and network is not None:
            from .darwin_network import merge

            self.network_pids = merge(rows, self.network_pids, touched, network)
        if not rows:
            raise RuntimeError("empty process enumeration")
        mem = psutil.virtual_memory()
        result = Snapshot(
            self.epoch,
            self.seq,
            now,
            psutil.cpu_percent(),
            mem.total,
            mem.available,
            rows,
            wall,
            tuple(psutil.cpu_percent(percpu=True)),
            namespaces,
            system_io(),
        )
        self.last = now
        self.previous = current
        self.rows = rows
        self.inventory = inventory
        self.touched = touched
        self.seq += 1
        return result
