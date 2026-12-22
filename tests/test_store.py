from __future__ import annotations

from typing import TYPE_CHECKING

from nacl.public import PrivateKey

from gadren.model import Row, Snapshot, difference
from gadren.protection import protect
from gadren.store import Machine, Reader, Recorder

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from pytest import LogCaptureFixture, MonkeyPatch

    from gadren._types import Fields
    from gadren.recording_schema import Publication
    from gadren.recording_schema import State as RecordingState


def test_creation_durability(
    monkeypatch: MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from gyldan_shared import Catalog, CreationWarning

    from gadren import recording_schema

    catalog = Mock(spec=Catalog)
    db = catalog.create.return_value
    db.creation_warnings = (
        CreationWarning("unconfirmed", "ReFS", "", "Sync uncertain"),
    )
    monkeypatch.setattr(recording_schema, "sys", SimpleNamespace(platform="win32"))
    recording_schema.create_database(catalog, "test")
    catalog.create.assert_called_once_with(
        "test", directory_durability="allow_best_effort"
    )
    assert "Sync uncertain" in caplog.text

    caplog.clear()
    db.creation_warnings = ()
    monkeypatch.setattr(recording_schema, "sys", SimpleNamespace(platform="linux"))
    recording_schema.create_database(catalog, "test")
    catalog.create.assert_called_with("test", directory_durability="required")
    assert not caplog.records


def test_history(tmp_path: Path) -> None:
    key = PrivateKey.generate()
    sealed = protect(
        bytes(key.public_key), "boot", 42, 1, {"arguments": ["FakeSecret449"]}
    )
    row = Row(42, 1, "test", None, 20, detail="protected", sealed=sealed)
    a = Snapshot("a", 0, 1, 10, 100, 40, {42: row})
    b = Snapshot("a", 1, 2, 12, 100, 41, {})
    with Recorder(tmp_path, Machine(age=5, bucket=2)) as rec:
        rec.append(difference(None, a), "boot", 100)
        with Reader(tmp_path, rec.name) as r:
            pinned = r.read(now=100)
            assert pinned.live(100)
            assert not r.read(now=150).live(150)
            rec.append(difference(a, b), "boot", 102)
            assert r.read(now=102).exits[42].sealed == sealed
            assert r.read(offset=1, now=102).sample == a
            rec.mark("gap")
            assert not r.read(now=102).live(102)
            rec.append(
                difference(None, Snapshot("b", 0, 3, 10, 100, 30, {42: row})),
                "boot",
                104,
            )
            assert r.read(now=104).gap
            assert r.read(now=106, offset=2).sample is None
    with Reader(tmp_path, rec.name) as r:
        sample = r.read(now=105).sample
        assert sample is not None and sample.epoch == "b"
        assert not r.read(now=105).live(105)
        assert r.read(now=112).sample is None
    assert pinned.sample == a
    assert not any(
        b"FakeSecret449" in f.read_bytes()
        for f in tmp_path.rglob("*")
        if f.is_file() and f.stat().st_size < 32 * 1024**2
    )


def test_size_expiry_and_watch(tmp_path: Path) -> None:
    import asyncio
    from contextlib import aclosing

    async def exercise() -> None:
        with (
            Recorder(tmp_path, Machine(size=420)) as rec,
            Reader(tmp_path, rec.name) as reader,
        ):
            async with aclosing(reader.watch()) as stream:
                assert (await anext(stream)).sample is None
                prev = None
                for seq in range(12):
                    new = Snapshot(
                        "a", seq, seq + 1, 20, 100, 40, {8: Row(8, 2, "X", rss=seq)}
                    )
                    batch = difference(prev, new)
                    rec.append(batch, "b")
                    rec.append(batch, "b")
                    prev = new
                view = await asyncio.wait_for(anext(stream), 3)
                assert view.sample == prev and view.logical <= 420
                assert reader.read(11).sample is None

    asyncio.run(exercise())


def test_stale_while_monitor_silent(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine()) as rec, Recorder(tmp_path, Machine()) as other:
        snap = Snapshot("first", 0, 100, 10, 1000, 300, {4: Row(4, 10, "fake")})
        rec.append(difference(None, snap), "boot", 10)
        with (
            Reader(tmp_path, rec.name) as reader,
            Reader(tmp_path, rec.name) as another,
        ):
            assert not reader.read(now=3600).live(3600)
            rec.configure(Machine(version="new"))
            other.append(difference(None, snap), "boot", 3599)
            assert not another.read(now=3600).live(3600)
            rec.mark("gap · disconnected")
            baseline = Snapshot("second", 0, 200, 10, 1000, 330, {})
            rec.append(difference(None, baseline), "boot", 3601)
            v = reader.read(now=3602)
            assert v.live(3602) and v.gap_since == 10 and "disconnected" in v.reason
            assert not v.exits and v.gaps == 1


def test_uncertain_commit(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    with Recorder(tmp_path, Machine()) as rec:
        snap = Snapshot("first", 0, 100, 10, 1000, 300, {})
        original = rec._publish

        def ambiguous(payload: Publication, state: RecordingState) -> None:
            original(payload, state)
            raise OSError("simulated lost result")

        monkeypatch.setattr(rec, "_publish", ambiguous)
        rec.append(difference(None, snap), "boot")
        rec.append(difference(None, snap), "boot")
        with Reader(tmp_path, rec.name) as reader:
            assert reader.read().sample == snap
            assert reader.read(1).sample is None


def test_rotation_both_limits_and_replay(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine(bucket=2, age=10, size=1200)) as rec:
        prev = None
        for i in range(12):
            snap = Snapshot("a", i, i + 1, 10, 100, 35, {6: Row(6, 1, "x", rss=i)})
            rec.append(difference(prev, snap), "b", i + 100)
            prev = snap
        with Reader(tmp_path, rec.name) as reader:
            assert reader.read(now=111).logical <= 1200
            assert reader.read(now=111, offset=11).sample is None
            previous = reader.read(now=111, offset=1).sample
            assert previous is not None and previous.rows[6].rss == 10
    with Reader(tmp_path, rec.name) as fresh:
        assert fresh.read(now=112).sample == snap
        assert fresh.read(now=121).sample is None


def test_machine_history_overlaps_and_retention(tmp_path: Path) -> None:
    import threading
    import time

    from gadren.history import position, query
    from gadren.live import Live
    from gadren.panels import State
    from gadren.timeline import positions

    now = int(time.time())

    def write(rec: Recorder, offsets: Iterable[float]) -> None:
        prev = None
        for seq, offset in enumerate(offsets):
            current = Snapshot("test", seq, seq + 1, 12, 100, 41, {})
            rec.append(difference(prev, current), "boot", now + offset)
            prev = current

    with Recorder(tmp_path, Machine()) as one:
        write(one, [-50, -30, -10])
    with Recorder(tmp_path, Machine(host="other")) as remote:
        write(remote, [-1])
    with Recorder(tmp_path, Machine(age=2)) as expired:
        write(expired, [-4])
    with Recorder(tmp_path, Machine()) as two:
        write(two, [-40, -30, 0])
        with Reader(tmp_path, two.name) as reader:
            live = reader.read()
        indexed, skipped, _ = positions(tmp_path, live.machine.host, threading.Event())
        assert not skipped
        ordered = sorted(indexed, reverse=True)
        assert ordered.pop(0) == position(live)
        current = live
        for offset, rec in [(-10, one), (-30, two), (-30, one), (-40, two), (-50, one)]:
            earlier, skipped = query(tmp_path, current)
            assert earlier is not None
            current = earlier
            assert not skipped and not current.live()
            assert (current.received, current.recording) == (now + offset, rec.name)
            assert ordered.pop(0) == position(current)
        assert not ordered
        assert query(tmp_path, current) == (None, False)
        closest, _ = query(tmp_path, live, until=now - 31)
        assert closest is not None and closest.received == now - 40
        s = State(Live(tmp_path, two.name), latest=live)
        s.seek(live.version, remote.name)
        assert s.blocked and not s.history


def test_graph_windows_use_time_across_recordings(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    import threading
    import time

    from gyldan_shared import CoreHandle

    from gadren.model import SystemIO
    from gadren.timeline import Timeline

    now = int(time.time())
    sample_ids: set[str] = set()

    def write(offsets: Iterable[float]) -> str:
        with Recorder(tmp_path, Machine(bucket=300)) as writer:
            previous = None
            for seq, offset in enumerate(offsets):
                current = Snapshot(
                    "epoch",
                    seq,
                    seq + 1,
                    seq + 2,
                    1000,
                    400 + seq,
                    {},
                    cpu_per_core=(float(seq), float(seq + 10)),
                    system_io=SystemIO(disk_read_bytes=seq * 100),
                )
                writer.append(difference(previous, current), "boot", now + offset)
                previous = current
            sample_ids.update(bucket.sample for bucket in writer.state.buckets)
            return writer.name

    write([-4000, -3600, -601])
    recording = write([-600, -61, -60, -3, 0])
    with Reader(tmp_path, recording, charts=True) as reader:
        latest = reader.read()
        previous = reader.read(offset=1)
    original_record = CoreHandle.record

    def selected_fields(handle: CoreHandle, identity: str) -> Fields:
        assert identity not in sample_ids, (
            "graphs must not enumerate every Sample property"
        )
        return original_record(handle, identity)

    monkeypatch.setattr(CoreHandle, "record", selected_fields)
    done = threading.Event()
    timeline = Timeline(tmp_path, done.set)
    try:
        timeline.observe(latest)
        assert done.wait(5)
        done.clear()
        _, status, progress = timeline.window(latest, 0)
        assert status and progress == (4, 8)
        deadline = time.monotonic() + 5
        while progress:
            assert done.wait(max(0, deadline - time.monotonic()))
            done.clear()
            _, status, progress = timeline.window(latest, 0)
        for seconds, count in [(60, 3), (600, 5), (3600, 7), (0, 8)]:
            rows, status, progress = timeline.window(latest, seconds)
            assert not status
            assert len(rows) == count
            assert rows[-1][1][:3] == (6, 1000, 404)
        rows, status, progress = timeline.window(previous, 60)
        assert not status
        assert [point[0] - now for point, _ in rows] == [-61, -60, -3]
        # Upgrade the same cached aggregate points independently for cores and
        # I/O. A later projection must retain details loaded by the first one.
        for options in ({"cores": True}, {"io": True}):
            deadline = time.monotonic() + 5
            while True:
                rows, status, progress = timeline.window(latest, 0, **options)
                if not progress:
                    break
                assert done.wait(max(0, deadline - time.monotonic()))
                done.clear()
            assert not status
        for _, values in rows:
            seq = values[0] - 2
            assert values[4] == (seq, seq + 10)
            assert values[5] == {
                "disk_read_bytes": seq * 100,
                "disk_written_bytes": None,
                "network_bytes_received": None,
                "network_bytes_sent": None,
                "network_packets_received": None,
                "network_packets_sent": None,
                "clock": seq + 1,
                "epoch": "epoch",
            }
    finally:
        timeline.close()


def test_size_rotation_failed_publication(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    import msgspec
    import pytest

    from gadren import directory

    def interrupted(*args: object) -> None:
        raise OSError("Main unavailable")

    with Recorder(tmp_path, Machine(bucket=10)) as rec:
        first = Snapshot(
            "e", 0, 1, 0, 1, 1, {i: Row(i, 4, "process", 10) for i in range(1, 10)}
        )
        second = Snapshot("e", 1, 2, 0, 1, 1, {})
        third = Snapshot("e", 2, 3, 0, 1, 1, {})
        rec.append(difference(None, first), "boot", 100)
        rec.append(difference(first, second), "boot", 110)
        limit = sum(b.size for b in rec.state.buckets)
        rec.configure(msgspec.structs.replace(rec.machine, size=limit))
        monkeypatch.setattr(directory, "publish", interrupted)
        with pytest.raises(OSError, match="Main unavailable"):
            rec.append(difference(second, third), "boot", 111)
    with Reader(tmp_path, rec.name) as reader:
        assert reader.read().version == 2
        assert reader.read(at=1).sample
