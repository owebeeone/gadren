"""Built-in capture adapters. No desktop session or private key needed."""

import hashlib
import os
import sys
import time
import uuid
from typing import NamedTuple

import msgspec
import psutil

from .model import Row, Snapshot
from .protection import protect


def boot_id():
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


def process_birth(p):
    if sys.platform == "win32":
        from .windows import inspect_target

        return inspect_target(p.pid)
    if sys.platform.startswith("linux"):
        from pathlib import Path

        # Kernel start ticks avoid round-tripping high precision via a float.
        return int(
            Path(os.sep, "proc", str(p.pid), "stat")
            .read_bytes()
            .rsplit(b")", 1)[1]
            .split()[19]
        )
    return round(p.create_time() * 1_000_000)


def portable():
    """psutil's platform extensions provide counters on Linux and Windows."""
    for pid in psutil.pids():
        try:
            p = psutil.Process(pid)
            birth = process_birth(p)
            info = p.as_dict(attrs=["name", "cpu_times", "memory_info", "num_threads"])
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
            )
        except (psutil.NoSuchProcess, FileNotFoundError):
            continue
        except (psutil.AccessDenied, PermissionError):
            yield (pid, 0, -1, -1, -1, b"Restricted", None)


def sweep():
    if sys.platform == "darwin":
        from . import _darwin

        return _darwin.sample(None, -1)[1]
    return portable()


def read_fields(pid, birth):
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


class Baseline(NamedTuple):
    birth: int
    used: int
    details: tuple
    name: str


class Sampler:
    def __init__(self, key=b"", *, adapter=sweep, details=read_fields):
        self.epoch = uuid.uuid4().hex
        self.boot = boot_id()
        self.key = key
        self.adapter = adapter
        self.details = details
        self.previous = {}
        self.inventory = None
        self.rows = {}
        self.touched = None
        self.seq = 0
        self.last = 0
        psutil.cpu_percent()

    def _metadata(self, pid, birth, prior):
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

    def sample(self):
        now = time.monotonic_ns()
        wall = time.time_ns()
        native = sys.platform == "darwin" and self.adapter is sweep
        inventory = None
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
        for reading in readings:
            pid, birth, used, rss, threads, raw, *extra = reading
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
            rows[pid] = Row(
                pid,
                birth,
                name,
                cpu,
                rss if rss >= 0 else None,
                extra[0] if extra else None,
                threads if threads >= 0 else None,
                details[0],
                details[1],
            )
            current[pid] = Baseline(
                birth,
                used,
                details,
                name,
            )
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
        )
        self.last = now
        self.previous = current
        self.rows = rows
        self.inventory = inventory
        self.touched = ([r[0] for r in readings] + gone) if native else None
        self.seq += 1
        return result
