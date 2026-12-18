"""Bounded process history shared by a live recording's Inspector and Graph tabs."""

from __future__ import annotations

import sys
import threading
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from itertools import islice
from queue import Empty, Queue
from typing import TYPE_CHECKING

from .reader import Reader

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ._types import Fields, Point
    from .process_chart import Usage

type Identity = tuple[str, int, int]


@dataclass
class Batch:
    identity: Identity
    points: tuple[Point, ...]
    future: Future[Usage]
    stop: threading.Event
    consumers: int = 1


class Backfill:
    """One active native reader per source. Only detached counters cross threads."""

    def __init__(self, root: Path, budget: int = 8 * 1024**2) -> None:
        self.root = root
        self.lock = threading.Lock()
        self.budget = budget
        self.size = 0
        self.values: OrderedDict[tuple[Identity, Point], tuple[Fields | None, int]] = (
            OrderedDict()
        )
        self.jobs: dict[Future[Usage], Batch] = {}
        self.queue: Queue[Batch | None] = Queue()
        self.running = False
        self.generation = 0

    def clear(self) -> None:
        with self.lock:
            self.generation += 1
            for job in self.jobs.values():
                job.stop.set()
            self.jobs.clear()
            self.values.clear()
            self.size = 0
            if self.running:
                self.queue.put(None)

    def _store(self, identity: Identity, result: Usage) -> None:
        for point, value in result.items():
            key = identity, point
            # Charge the container, scalar values, keys and an allowance for
            # the OrderedDict node. Count shared strings conservatively.
            cost = 192 + sum(
                sys.getsizeof(item)
                for item in (key, identity, point, *identity, *point, value)
            )
            if value:
                cost += sum(map(sys.getsizeof, value.values()))
            old = self.values.pop(key, None)
            self.size += cost - (old[1] if old else 0)
            self.values[key] = value, cost
            while self.size > self.budget:
                self.size -= self.values.popitem(last=False)[1][1]

    def remember(self, identity: Identity, generation: int, values: Usage) -> None:
        with self.lock:
            if self.generation == generation:
                self._store(identity, values)

    def request(
        self, identity: Identity, points: Sequence[Point], values: Usage, *, start: bool
    ) -> tuple[int, Batch | None]:
        """Fill cached points. Join any overlap before scheduling the remainder."""
        with self.lock:
            missing = []
            for point in points:
                key = identity, point
                if key in self.values:
                    values[point] = self.values[key][0]
                    self.values.move_to_end(key)
                else:
                    missing.append(point)
            if not missing or not start:
                return len(missing), None
            wanted = set(missing)
            for job in self.jobs.values():
                if job.identity == identity and not wanted.isdisjoint(job.points):
                    job.consumers += 1
                    return len(missing), job
            recording = missing[-1][1]
            batch = tuple(
                islice((p for p in reversed(missing) if p[1] == recording), 256)
            )
            job = Batch(identity, batch, Future(), threading.Event())
            self.jobs[job.future] = job
            self.queue.put(job)
            if not self.running:
                self.running = True
                threading.Thread(
                    target=self._run, daemon=True, name="gadren-backfill"
                ).start()
            return len(missing), job

    def release(self, future: Future[Usage]) -> None:
        with self.lock:
            job = self.jobs.get(future)
            if job:
                job.consumers -= 1
                if not job.consumers:
                    job.stop.set()
                    del self.jobs[future]

    def _run(self) -> None:
        from .process_chart import read_usage

        reader = None
        while True:
            try:
                job = self.queue.get(timeout=1)
            except Empty:
                job = None
            if job is None:
                if reader:
                    reader.__exit__()
                    reader = None
                with self.lock:
                    if self.queue.empty():
                        self.running = False
                        return
                continue
            if job.stop.is_set():
                job.future.cancel()
                continue
            try:
                recording = job.points[0][1]
                if reader is None or reader.name != recording:
                    if reader:
                        reader.__exit__()
                        reader = None
                    reader = Reader(self.root, recording)
                result = read_usage(
                    self.root, job.identity, job.points, job.stop, session=reader
                )
            except Exception as exc:  # noqa: BLE001 - transport the failure to each waiting tab
                if reader:
                    reader.__exit__()
                    reader = None
                with self.lock:
                    self.jobs.pop(job.future, None)
                job.future.set_exception(exc)
            else:
                with self.lock:
                    if self.jobs.pop(job.future, None):
                        self._store(job.identity, result)
                if job.stop.is_set():
                    job.future.cancel()
                else:
                    job.future.set_result(result)
