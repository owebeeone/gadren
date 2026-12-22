"""Share Gyldan's mapped segments and allocation indexes within this process."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from weakref import finalize

if TYPE_CHECKING:
    from collections.abc import Callable

    from gyldan_shared import Catalog, NativeDatabaseSession


@dataclass
class _Entry:
    session: NativeDatabaseSession
    read_only: bool
    users: int = 0


_lock = threading.RLock()
_current: dict[tuple[Path, str], _Entry] = {}


def _after_fork() -> None:
    global _lock
    _lock = threading.RLock()
    _current.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def _release(key: tuple[Path, str], entry: _Entry, pid: int) -> None:
    if pid != os.getpid():
        return
    with _lock:
        entry.users -= 1
        if not entry.users:
            if _current.get(key) is entry:
                del _current[key]
            entry.session.close()


class Lease:
    """Own one reference. Only the last user may close the native session.

    Gyldan serializes native calls on a connection. Gadren coordinates Main
    edits separately and owns each recording's overlay writer exclusively.
    Readers must use committed snapshots, even when a writer is mid-edit.
    Isolated readers own a separate connection whose mappings drain on close.
    """

    def __init__(
        self,
        catalog: Catalog,
        name: str,
        *,
        writer: Callable[[], NativeDatabaseSession] | None = None,
        isolated: bool = False,
    ) -> None:
        self._key = (Path(catalog.path).resolve(), name)
        with _lock:
            entry = None if isolated else _current.get(self._key)
            # Never upgrade an existing read-only session in place. Its users
            # can finish on the original session while new users join the writer.
            if entry is None or (writer is not None and entry.read_only):
                db = (
                    writer()
                    if writer is not None
                    else catalog.open(name=name, read_only=True)
                )
                entry = _Entry(db, writer is None)
                if not isolated:
                    _current[self._key] = entry
            entry.users += 1
            self._entry = entry
            # An abandoned history reader must not pin the whole database.
            self._release = finalize(self, _release, self._key, entry, os.getpid())
            self._release.atexit = False

    @property
    def session(self) -> NativeDatabaseSession:
        if not self._release.alive:
            raise RuntimeError("database lease closed")
        return self._entry.session

    def close(self, *, retire: bool = False) -> None:
        if retire:
            # Recover an ambiguous commit on a fresh connection. Leave other
            # users running and never evict an already-replaced session.
            with _lock:
                if self._release.alive and _current.get(self._key) is self._entry:
                    del _current[self._key]
        self._release()

    def __enter__(self) -> NativeDatabaseSession:
        return self.session

    def __exit__(self, *exc: object) -> None:
        self.close()
