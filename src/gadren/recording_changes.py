"""Coalesce directory changes and commits on a recording's current overlay."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from gyldan_core.changes import ChangeHandle, ChangeMonitor
from gyldan_shared.changes import _DirectoryWaker

from .directory import directory_state
from .recording_schema import DATABASE, _entries, _resolve

if TYPE_CHECKING:
    from collections.abc import Iterator

    from gyldan_shared import Catalog, CoreHandle


@contextmanager
def changes_for(catalog: Catalog, recording: str) -> Iterator[ChangeHandle]:
    # Catalog.open_changes can only open named handles. The overlay is
    # addressed by UUID and changes on rotation. Give the monitor its own
    # read session so the viewer never shares a handle across threads.
    with catalog.open(name=DATABASE, read_only=True) as db:
        main = db.get_handle()
        revision = -1
        child: CoreHandle | None = None
        directory: tuple[str, ...] = ()

        def version() -> tuple[tuple[str, ...], int]:
            nonlocal revision, child, directory
            if main.change != revision:
                head = main.snapshot(committed=True)
                state = directory_state(head, recording)
                directory = tuple(sorted(_entries(head, state)))
                if not state.buckets:
                    child = None
                elif child is None or child.get_id() != state.buckets[-1].handle:
                    child = _resolve(main, state.buckets[-1].handle)
                revision = head.change
            return directory, child.change if child else revision

        waker = _DirectoryWaker(str(Path(catalog.path) / ".gyldan"))
        try:
            monitor = ChangeMonitor(version, interval=0.5)
            waker.add(monitor)
            with ChangeHandle(
                monitor, db.database_id(), main.get_id(), include_initial=True
            ) as changes:
                yield changes
        finally:
            waker.stop()
