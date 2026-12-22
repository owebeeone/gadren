"""Regression checks for shared history, independent subscribers and expiry."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import msgspec

from gadren.backfill import Backfill
from gadren.history import position
from gadren.model import Row, Snapshot, difference
from gadren.store import Machine, Reader, Recorder
from gadren.timeline import Timeline

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path

    from gyldan_shared import CoreHandle
    from pytest import MonkeyPatch

    from gadren._types import Check, Point, RecordChange, SystemValues
    from gadren.process_chart import Usage


def test_live_publication_reads_committed_identity_and_status(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gyldan_shared import CoreHandle

    with Recorder(tmp_path, Machine(metrics_only=True)) as rec:
        snap = Snapshot("e", 0, 1, 0, 1, 1, {3: Row(3, 4, "process")})
        rec.append(difference(None, snap), "boot", 100)
        bucket = rec.state.buckets[-1]
        original = CoreHandle.record

        def checked(handle: CoreHandle, key: str) -> object:
            assert key not in (bucket.cursor, bucket.sample)
            return original(handle, key)

        with Reader(tmp_path, rec.name, charts=True) as reader:
            with monkeypatch.context() as patch:
                patch.setattr(CoreHandle, "record", checked)
                assert reader.read().sample == snap
                rec.mark("disconnected")
                view = reader.read()
                assert view.status == "disconnected" and view.sample == snap
            # A separate viewer has no local publication to consult.
            rec.publication = None
            with Reader(tmp_path, rec.name, isolated=True) as other:
                assert other.read().sample == snap


def test_positions_verify_prefix_and_extend_after_restart(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from pathlib import Path

    from gyldan_shared import CoreHandle

    from gadren import position_cache

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    visits: list[int] = []
    original = CoreHandle.at

    def trace(handle: CoreHandle, change: int) -> CoreHandle:
        if handle.get_id() == rec.state.buckets[-1].handle:
            visits.append(change)
        return original(handle, change)

    with Recorder(tmp_path, Machine(metrics_only=True)) as rec:
        old = None
        for i in range(4):
            snap = Snapshot("e", i, i + 1, 0, 1, 1, {})
            rec.append(difference(old, snap), "boot", 100 + i)
            old = snap

        def scan() -> list[Point]:
            visits.clear()
            with Reader(tmp_path, rec.name, isolated=True) as reader:
                return list(reader.sample_positions(lambda: None))

        monkeypatch.setattr(CoreHandle, "at", trace)
        points = scan()
        assert len(points) == 4
        rec.mark("disconnected")
        rec.append(difference(None, Snapshot("f", 0, 5, 0, 1, 1, {})), "boot", 104)
        expected = [*points, (104, rec.name, rec.state.version)]
        assert scan() == expected
        assert visits == [rec.state.version, points[-1][2]]
        assert scan() == expected and visits == [rec.state.version]
        (index,) = (tmp_path / ".gadren" / "positions").iterdir()
        # Even an intact cache for the right version needs a matching token.
        position_cache.save(index, position_cache.Prefix("other", [(1, 1), (2, 6)]))
        assert scan() == expected and len(visits) == 5
        index.write_bytes(b"truncated")
        assert scan() == expected and len(visits) == 5


def test_overlap_and_cancellation(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    from gadren import process_chart

    entered, resume = threading.Event(), threading.Event()
    original = process_chart.read_usage

    def pause(*args: object, **kwargs: object) -> Usage:
        entered.set()
        assert resume.wait(5)
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(process_chart, "read_usage", pause)
    with Recorder(tmp_path, Machine(metrics_only=True)) as rec:
        old = None
        for i in range(3):
            sample = Snapshot("e", i, i + 1, 0, 1, 1, {3: Row(3, 4, "process", 10 + i)})
            rec.append(difference(old, sample), "boot", 100 + i)
            old = sample
        points: list[Point] = [(100.0 + i, rec.name, i + 1) for i in range(3)]
        cache = Backfill(tmp_path)
        key = ("boot", 3, 4)
        try:
            _, first = cache.request(key, points[1:], {}, start=True)
            assert first and entered.wait(5)
            _, second = cache.request(key, points, {}, start=True)
            assert second is first
            cache.release(first.future)
            assert not second.stop.is_set()
            resume.set()
            second.future.result(5)
            data: Usage = {}
            left, wider = cache.request(key, points, data, start=True)
            assert left == 1 and wider and wider.points == (points[0],)
            assert {v["cpu"] for v in data.values() if v} == {11, 12}
            wider.future.result(5)
            assert cache.request(key, points, {}, start=True) == (0, None)
            assert cache.request(("another", 3, 4), points, {}, start=False) == (
                3,
                None,
            )
            assert cache.request(("boot", 3, 5), points, {}, start=False) == (3, None)
            assert 0 < cache.size <= cache.budget
            cache.clear()
            assert not cache.size and cache.request(key, points, {}, start=False) == (
                3,
                None,
            )
        finally:
            resume.set()
            cache.clear()


def test_reuse_requires_exact_retained_observation(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine(metrics_only=True)) as rec:
        rec.append(difference(None, Snapshot("e", 0, 1, 0, 1, 1, {})), "boot")
        with Reader(tmp_path, rec.name) as reader:
            view = reader.read()
        timeline = Timeline(tmp_path, lambda: None)
        timeline.last = view
        timeline.recent[position(view)] = view
        try:
            cached = timeline.lookup(
                (None, view.recording, view.version), view.commit_id
            )
            assert cached and cached.offset and not cached.live()
            assert cached.sample is view.sample
            assert not timeline.lookup(position(view), "other")
            assert not timeline.lookup(
                (view.received + 1, view.recording, view.version)
            )
            assert not timeline.lookup((None, "other", view.version))
            expired = msgspec.structs.replace(
                view, machine=Machine(age=1), received=time.time() - 2
            )
            timeline.remember(expired, timeline.backfill.generation)
            assert not timeline.lookup((None, view.recording, view.version))
            timeline.observe(
                msgspec.structs.replace(view, visible_entries=frozenset(), sample=None)
            )
            assert not timeline.lookup(position(view))
            assert not timeline.past and not timeline.recent
        finally:
            timeline.close()


def test_directory_and_targeted_lookup(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gyldan_shared import CoreHandle

    from gadren.catalog_index import directory

    with (
        Recorder(tmp_path, Machine(host="left")) as left,
        Recorder(tmp_path, Machine(host="right")) as right,
    ):
        sample = Snapshot("e", 0, 1, 0, 1, 1, {})
        for writer in (left, right):
            writer.append(difference(None, sample), "boot")
        with monkeypatch.context() as patch:

            def unexpected(*args: object) -> None:
                raise AssertionError("opening a directory must not open child handles")

            patch.setattr(CoreHandle, "iterator", unexpected)
            patch.setattr(CoreHandle, "child_by_id", unexpected, raising=False)
            assert {r.machine.host for r in directory(tmp_path).runs} == {
                "left",
                "right",
            }

        if lookup := getattr(CoreHandle, "child_by_id", None):
            touched = []

            def track(handle: CoreHandle, identity: str) -> CoreHandle:
                touched.append(identity)
                return lookup(handle, identity)

            monkeypatch.setattr(CoreHandle, "child_by_id", track)
            monkeypatch.setattr(CoreHandle, "iterator", unexpected)
            with Reader(tmp_path, left.name) as reader:
                assert reader.read().sample == sample

                # Eager native history enumeration holds the shared connection
                # until every old transaction has been materialized.
                def eager_history(*args: object) -> None:
                    raise AssertionError(
                        "sample indexing must not enumerate native history"
                    )

                monkeypatch.setattr(CoreHandle, "iterator_for", eager_history)
                assert list(reader.sample_positions(lambda: None))
                assert touched == [left.state.buckets[-1].handle]


def test_history_worker_reader_lifetime(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gadren.live import Live
    from gadren.timeline import HistoryWorker

    calls: list[tuple[str, str, int]] = []
    closed = threading.Event()

    class TrackedReader(Reader):
        def __init__(self, root: Path, name: str, *, charts: bool = False) -> None:
            super().__init__(root, name, charts=charts)
            calls.append(("open", name, threading.get_ident()))

        def __exit__(self, *args: object) -> None:
            super().__exit__(*args)
            calls.append(("close", self.name, threading.get_ident()))
            closed.set()

    monkeypatch.setattr("gadren.timeline.Reader", TrackedReader)
    with (
        Recorder(tmp_path, Machine(bucket=2)) as rec,
        Recorder(tmp_path, Machine()) as other,
    ):
        previous = None
        for i in range(6):
            sample = Snapshot("epoch", i, i + 1, i, 100, 50, {})
            rec.append(difference(previous, sample), "boot", 100 + i)
            other.append(difference(previous, sample), "boot", 100 + i)
            previous = sample
        source = Live(tmp_path, rec.name)
        with Reader(tmp_path, rec.name) as live:
            source.latest = source.timeline.last = live.read()
        worker = HistoryWorker(source, lambda _: None)
        worker.IDLE_SECONDS = 10.0

        def seek(name: str, version: int) -> int | None:
            worker.submit((None, name, version))
            assert worker.pending
            view, _ = worker.pending.result(timeout=5)
            return view.version if view else None

        try:
            assert seek(rec.name, 5) == 5
            assert seek(rec.name, 4) == 4
            with Reader(tmp_path, rec.name) as reader:
                recent = reader.read(at=3)
                source.timeline.recent[position(recent)] = recent
            assert len(calls) == 1
            owner = calls[0][2]
            assert owner != threading.get_ident()
            # A withdrawn bucket is invisible even before a live update
            # invalidates the timeline's generation.
            with rec.h.transaction():
                rec.h.remove_from_folder(
                    rec.state.directory, rec.state.buckets[1].entry
                )
            assert seek(rec.name, 4) is None
            assert seek(rec.name, 3) is None
            assert calls[-1] == ("close", rec.name, owner)
            assert seek(rec.name, 2) == 2
            source.timeline.close()
            assert seek(rec.name, 1) == 1
            assert calls[-2:] == [("close", rec.name, owner), ("open", rec.name, owner)]
            assert seek(other.name, 1) == 1
            assert calls[-2:] == [
                ("close", rec.name, owner),
                ("open", other.name, owner),
            ]
            closed.clear()
            worker.IDLE_SECONDS = 0.05
            assert seek(other.name, 2) == 2
            assert closed.wait(3)
            assert calls[-1] == ("close", other.name, owner)
            worker.IDLE_SECONDS = 10.0
            assert seek(other.name, 3) == 3
            assert calls[-1] == ("open", other.name, owner)
            closed.clear()
        finally:
            worker.close()
            source.timeline.close()
        assert closed.wait(3)
        assert calls[-1] == ("close", other.name, owner)


def test_superseded_history_read_cannot_publish(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from concurrent.futures import CancelledError

    import pytest

    from gadren import records
    from gadren.live import Live
    from gadren.timeline import HistoryWorker

    entered, resume = threading.Event(), threading.Event()
    original = records._baseline

    def pause(fixed: CoreHandle, check: Check) -> Iterator[RecordChange]:
        entered.set()
        assert resume.wait(5)
        yield from original(fixed, check)

    with Recorder(tmp_path, Machine()) as rec:
        first = Snapshot("epoch", 0, 1, 0, 1, 1, {})
        second = Snapshot("epoch", 1, 2, 0, 1, 1, {})
        rec.append(difference(None, first), "boot")
        rec.append(difference(first, second), "boot")
        source = Live(tmp_path, rec.name)
        worker = HistoryWorker(source, lambda _: None)
        monkeypatch.setattr(records, "_baseline", pause)
        try:
            worker.submit((None, rec.name, 1))
            stale = worker.pending
            assert stale and entered.wait(5)
            worker.submit((None, rec.name, 2))
            resume.set()
            with pytest.raises(CancelledError):
                stale.result(timeout=5)
            assert worker.pending
            view, _ = worker.pending.result(timeout=5)
            assert view and view.sample == second
            assert list(source.timeline.past) == [(rec.name, 2)]
        finally:
            resume.set()
            worker.close()
            source.timeline.close()


def test_reacquired_metrics(tmp_path: Path) -> None:
    from gadren.process_chart import read_usage

    with (
        Recorder(tmp_path, Machine(metrics_only=True)) as rec,
        Reader(tmp_path, rec.name) as reader,
    ):
        old = None
        points: list[Point] = []
        for i, birth in enumerate((4, 0, 4)):
            sample = Snapshot(
                "e",
                i,
                i + 1,
                0,
                1,
                1,
                {3: Row(3, birth, "process", rss=10 + i)},
            )
            rec.append(difference(old, sample), "boot", 100 + i)
            old = sample
            points.append((100.0 + i, rec.name, i + 1))
            if birth:
                identity = ("boot", 3, 4)
                stop = threading.Event()
                retained = read_usage(tmp_path, identity, points, stop, session=reader)
                assert retained[points[-1]]
                assert retained == read_usage(tmp_path, identity, points, stop)


def test_system_history_readers_are_bounded_and_progress_is_serialized(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gadren import timeline as module

    caller = threading.get_ident()
    barrier = threading.Barrier(4)
    lock = threading.Lock()
    active = peak = 0
    owners: set[int] = set()
    callbacks: list[int] = []
    points = [(float(i), "one-recording", i + 1) for i in range(1024)]
    result: dict[Point, SystemValues] = {}

    def read(
        root: Path,
        chunk: list[Point],
        stop: threading.Event,
        publish: Callable[[dict[Point, SystemValues]], None],
        *,
        cores: bool,
        io: bool,
    ) -> dict[Point, SystemValues]:
        nonlocal active, peak
        assert not cores and not io
        with lock:
            active += 1
            peak = max(peak, active)
            owners.add(threading.get_ident())
        try:
            barrier.wait(timeout=5)
            batch: dict[Point, SystemValues] = {
                point: (1, 2, 3, False, None, None) for point in chunk
            }
            publish(batch)
            stop.wait(0.3)
            return {}
        finally:
            with lock:
                active -= 1

    def publish(batch: dict[Point, SystemValues]) -> None:
        callbacks.append(threading.get_ident())
        result.update(batch)

    monkeypatch.setattr(module, "_system_chunk", read)
    result.update(
        module.system_values(
            tmp_path,
            points,
            threading.Event(),
            publish,
            cores=False,
            io=False,
            workers=100,
        )
    )
    assert peak == 4 and len(owners) == 4
    assert set(result) == set(points)
    assert callbacks and all(owner == caller for owner in callbacks)


def test_superseded_system_history_cannot_publish_or_clear_new_fetch(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gadren import timeline as module

    entered, resume = threading.Event(), threading.Event()
    old = threading.Event()
    point = (1.0, "recording", 1)
    values: SystemValues = (1, 2, 3, False, (), {})
    timeline = Timeline(tmp_path, lambda: None)
    timeline.stop = old
    timeline.fetching = True

    def read(
        root: Path,
        missing: Iterable[Point],
        stop: threading.Event,
        publish: Callable[[dict[Point, SystemValues]], None],
        **options: bool,
    ) -> dict[Point, SystemValues]:
        entered.set()
        assert resume.wait(5)
        publish({point: values})
        return {point: values}

    monkeypatch.setattr(module, "system_values", read)
    worker = threading.Thread(target=timeline._fetch, args=([point], old, True, True))
    worker.start()
    try:
        assert entered.wait(5)
        timeline.close()
        timeline.stop = threading.Event()
        timeline.fetching = True
        resume.set()
        worker.join(timeout=5)
        assert not worker.is_alive()
        assert not timeline.system and timeline.fetching
    finally:
        resume.set()
        worker.join(timeout=5)
        timeline.close()
