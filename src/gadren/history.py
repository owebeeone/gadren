"""A machine's timeline uses receipt time across independent Gyldan recordings."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, NamedTuple

import msgspec

from .store import Machine, Reader, State, View, fresh

if TYPE_CHECKING:
    from pathlib import Path

    from ._types import Check, Point, SearchResult
    from .records import HistoryRows

READ_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    KeyError,
    IndexError,
    msgspec.DecodeError,
)


class LiveStatus(NamedTuple):
    """Only keep the cursor fields needed by the picker, never the process rows."""

    status: str
    version: int
    received: float
    started: float = 0


class Recording(NamedTuple):
    name: str
    machine: Machine
    state: State | LiveStatus

    def live(self, now: float) -> bool:
        return bool(self.state.version) and fresh(
            self.machine, self.state.status, self.state.received, now
        )

    def rank(self, now: float) -> tuple[bool, bool, float, float, str]:
        # A newly created or abandoned recording must not displace a live one.
        retained = bool(self.state.version) and (
            not self.machine.age or now - self.state.received < self.machine.age
        )
        return (
            self.live(now),
            retained,
            self.state.received,
            self.state.started,
            self.name,
        )


def inventory(root: Path, *, host: str) -> tuple[list[Recording], bool]:
    """Resolve only candidates from the requested machine."""
    from .catalog_index import directory

    data = directory(root)
    runs = []
    unavailable = bool(data.notice)
    for candidate in data.runs:
        if candidate.machine.host != host:
            continue
        name = candidate.name
        try:
            with Reader(root, name) as reader:
                runs.append(Recording(name, *reader.metadata()))
        except READ_ERRORS:
            unavailable = True
    return runs, unavailable


def position(view: View) -> Point:
    return view.received, view.recording, view.version


def query(
    root: Path,
    current: View,
    *,
    until: float | None = None,
    history: HistoryRows | None = None,
    check: Check = lambda: None,
) -> SearchResult:
    """Step back one observation, or seek to the end of a local clock second."""
    now = time.time()
    cursor = position(current) if until is None else (until + 1, "", 0)
    runs, unavailable = inventory(root, host=current.machine.host)
    best = None
    for run in sorted(runs, key=lambda r: r.state.received, reverse=True):
        check()
        if run.machine.host != current.machine.host or not run.state.version:
            continue
        if best and run.state.received < best.received:
            break
        try:
            with Reader(root, run.name, charts=history is not None) as reader:
                candidate: View | None
                if until is None and run.name == current.recording:
                    # Within a run the previous pointer is exact and constant cost.
                    candidate = reader.read(
                        1, at=current.version, now=now, history=history, check=check
                    )
                else:
                    candidate = reader.before(cursor, now, history=history, check=check)
        except READ_ERRORS:
            unavailable = True
            continue
        if (
            not candidate
            or not candidate.sample
            or candidate.machine.host != current.machine.host
        ):
            continue
        if position(candidate) < cursor and (
            not best or position(candidate) > position(best)
        ):
            best = candidate
    return best, unavailable
