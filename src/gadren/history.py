"""A machine's timeline uses receipt time across independent Gyldan recordings."""

import time
from typing import NamedTuple

import msgspec

from .store import Machine, Reader, State, fresh, sessions

READ_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    KeyError,
    IndexError,
    msgspec.DecodeError,
)


class Recording(NamedTuple):
    name: str
    machine: Machine
    state: State

    def live(self, now):
        return bool(self.state.version) and fresh(
            self.machine, self.state.status, self.state.received, now
        )

    def rank(self, now):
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


def inventory(root):
    """Read only metadata. A damaged recording must not hide healthy peers."""
    runs = []
    unavailable = False
    for name in sessions(root):
        try:
            with Reader(root, name) as reader:
                runs.append(Recording(name, *reader.metadata()))
        except READ_ERRORS:
            unavailable = True
    return runs, unavailable


def position(view):
    return view.received, view.recording, view.version


def query(root, current, *, until=None, history=None, check=lambda: None):
    """Step back one observation, or seek to the end of a local clock second."""
    now = time.time()
    cursor = position(current) if until is None else (until + 1, "", 0)
    runs, unavailable = inventory(root)
    best = None
    for run in sorted(runs, key=lambda r: r.state.received, reverse=True):
        check()
        if run.machine.host != current.machine.host or not run.state.version:
            continue
        if best and run.state.received < best.received:
            break
        try:
            with Reader(root, run.name, charts=history is not None) as reader:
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
