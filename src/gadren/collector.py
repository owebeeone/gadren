"""Sample native OS counters without requiring a desktop session."""

import socket
import time
from collections.abc import Iterator
from dataclasses import dataclass
from threading import Event

import psutil


@dataclass(frozen=True, slots=True)
class Process:
    pid: int
    name: str
    cpu: float | None
    rss: int | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    host: str
    timestamp: int
    cpu: float
    total: int
    available: int
    processes: tuple[Process, ...]


class Sampler:
    def __init__(self):
        self.host = socket.gethostname()
        self.previous: dict[tuple[int, float], tuple[float, float]] = {}
        psutil.cpu_percent()  # Prime the system delta on the sampling thread.

    def sample(self) -> Snapshot:
        rows = []
        current = {}
        for pid in psutil.pids():
            try:
                # Fresh handles avoid sharing process_iter's PID cache across tabs.
                info = psutil.Process(pid).as_dict(
                    attrs=["name", "create_time", "cpu_times", "memory_info"]
                )
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                rows.append(Process(pid, "Restricted", None, None))
                continue

            cpu = None
            times = info["cpu_times"]
            if times is not None and info["create_time"] is not None:
                key = (pid, info["create_time"])
                now = time.monotonic()
                used = times.user + times.system
                current[key] = (now, used)
                if key in self.previous:
                    start, base = self.previous[key]
                    if now > start and used >= base:
                        cpu = round(100 * (used - base) / (now - start), 1)
            memory = info["memory_info"]
            name = (info["name"] or "Restricted").encode(errors="replace").decode()
            rows.append(Process(pid, name, cpu, memory.rss if memory else None))

        self.previous = current
        mem = psutil.virtual_memory()
        return Snapshot(self.host, int(time.time()), psutil.cpu_percent(),
                        mem.total, mem.available, tuple(rows))


def samples(interval: float, stop: Event) -> Iterator[Snapshot]:
    sampler = Sampler()
    sampler.sample()
    if stop.wait(min(0.25, interval)):
        return
    while not stop.is_set():
        start = time.monotonic()
        yield sampler.sample()
        stop.wait(max(0, interval - (time.monotonic() - start)))
