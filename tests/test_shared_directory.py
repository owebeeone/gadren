"""Independent monitors publish through one catalog and schema."""

from __future__ import annotations

import asyncio
import multiprocessing
from contextlib import aclosing
from typing import TYPE_CHECKING

import pytest

from gadren.model import Snapshot, difference
from gadren.store import Catalog, Machine, Reader, Recorder, sessions

if TYPE_CHECKING:
    from collections.abc import Iterator
    from multiprocessing.synchronize import Barrier
    from pathlib import Path

    from pytest import MonkeyPatch

    from gadren._types import Delivery


def _record(root: Path, host: str, gate: Barrier) -> None:
    gate.wait(15)
    with Recorder(root, Machine(host=host, bucket=2)) as rec:
        previous = None
        for seq in range(4):
            gate.wait(15)
            sample = Snapshot(host or "mac", seq, seq + 1, 10, 100, 50, {})
            rec.append(difference(previous, sample), "boot", 100 + seq)
            previous = sample


def test_existing_bucket_handle_property_upgrades_without_rewriting_ids(
    tmp_path: Path,
) -> None:
    from gyldan_core import HandleEnum, PropertyType
    from gyldan_core.errors import NotAcceptable

    from gadren.directory import install
    from gadren.recording_schema import create_database

    with create_database(Catalog(tmp_path), "gadren") as db:
        main = db.get_handle()
        with main.transaction():
            main.define_concept("Recording", {})
            main.install_folders()
            main.define_concept(
                "Bucket", {"handle_id": "string"}, extends=("FolderEntry",)
            )
        child = main.create_handle(HandleEnum.OVERLAY)
        with main.transaction():
            bucket = main.create_record("Bucket", {"handle_id": child.get_id()})
        with main.transaction():
            install(main)
        definition = main.get_concept("Bucket").get_property_definition("handle_id")
        typed = hasattr(PropertyType, "HANDLE")
        assert definition.get_property("property_type").value == (
            "handle" if typed else "string"
        )
        assert main.record(bucket)["properties"]["handle_id"] == child.get_id()
        upgraded = main.change
        with main.transaction():
            install(main)
        assert main.change == upgraded
        if typed:
            with pytest.raises(NotAcceptable), main.transaction():
                main.set(bucket, "handle_id", "not a handle UUID")


def test_concurrent_creation_and_rotation(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    hosts = {"pi", "windows", ""}
    gate = ctx.Barrier(len(hosts))
    jobs = [ctx.Process(target=_record, args=(tmp_path, host, gate)) for host in hosts]
    for job in jobs:
        job.start()
    try:
        for job in jobs:
            job.join(30)
            assert job.exitcode == 0
    finally:
        for job in jobs:
            if job.is_alive():
                job.terminate()
                job.join(5)

    [database] = Catalog(tmp_path).databases()
    assert database.name == "gadren"
    names = sessions(tmp_path)
    assert len(names) == len(hosts)
    seen = set()
    for name in names:
        with Reader(tmp_path, name, charts=True) as reader:
            machine, state = reader.metadata()
            seen.add(machine.host)
            assert len(state.buckets) == 2
            assert state.status == "stopped" and not state.gaps
            assert reader.h.record(state.directory)["properties"]["name"] == (
                machine.host or "Local"
            )
            assert not reader.h.records("Session")
            assert len(list(reader.h.iterator())) == 1 + 2 * len(hosts)
            for i in range(4):
                view = reader.read(i)
                assert view.sample is not None
                assert (view.sample.epoch, view.sample.seq) == (
                    machine.host or "mac",
                    3 - i,
                )
                assert len(view.trend) == 4 - i
    assert seen == hosts


def test_overlay_only_refresh_and_same_host_restart(tmp_path: Path) -> None:
    async def run() -> None:
        with (
            Recorder(tmp_path, Machine(host="pi")) as pi,
            Recorder(tmp_path, Machine(host="windows")) as win,
            Reader(tmp_path, pi.name) as reader,
        ):
            first = Snapshot("pi", 0, 1, 10, 100, 50, {})
            pi.append(difference(None, first), "boot", 100)
            win.append(difference(None, first), "boot", 100)
            revision = pi.h.change
            async with aclosing(reader.watch()) as stream:
                assert (await anext(stream)).sample == first
                next_pi = asyncio.create_task(anext(stream))
                second = Snapshot("pi", 1, 2, 20, 100, 40, {})
                win.append(difference(first, second), "boot", 101)
                await asyncio.sleep(0.6)
                assert not next_pi.done()
                pi.append(difference(first, second), "boot", 101)
                assert (await asyncio.wait_for(next_pi, 3)).sample == second
                pi.mark("gap")
                assert (await asyncio.wait_for(anext(stream), 3)).status == "gap"
                assert pi.h.change == revision
        with Recorder(tmp_path, Machine(host="pi")) as again:
            assert again.state.directory == pi.state.directory
            assert again.state.directory != win.state.directory
            again.append(difference(None, first), "boot", 102)
            with Reader(tmp_path, pi.name) as old, Reader(tmp_path, again.name) as new:
                assert old.read().sample == second
                assert new.read().sample == first
                assert new.read(1).sample is None
                assert len(new.h.records("Folder")) == 2

    asyncio.run(run())


def test_withdrawal_never_falls_through_to_another_bucket(tmp_path: Path) -> None:
    with (
        Recorder(tmp_path, Machine(bucket=2)) as rec,
        Reader(tmp_path, rec.name, charts=True) as reader,
    ):
        prior = None
        for i in range(5):
            sample = Snapshot("test", i, i + 1, 1, 100, 50, {})
            rec.append(difference(prior, sample), "boot", 100 + i)
            prior = sample
        first, middle, latest = rec.state.buckets
        assert len(reader.read().trend) == 5
        with rec.h.transaction():
            rec.h.remove_from_folder(rec.state.directory, middle.entry)
        assert reader.read(1).sample is None
        assert reader.read(at=middle.first).sample is None
        assert reader.read(at=first.first).sample is not None
        assert len(reader.read().trend) == 1
        with rec.h.transaction():
            rec.h.remove_from_folder(rec.state.directory, latest.entry)
        remaining = reader.read(now=102)
        assert remaining.sample is not None and remaining.sample.seq == 1
        assert not remaining.live(102)


def test_failed_rollover_marks_last_published_session(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from gadren import directory

    first = Snapshot("one", 0, 1, 10, 100, 25, {})
    second = Snapshot("one", 1, 2, 20, 100, 25, {})

    def fail(*args: object) -> None:
        raise OSError("unavailable directory")

    with (
        pytest.raises(OSError, match="unavailable directory"),
        Recorder(tmp_path, Machine(bucket=1)) as writer,
    ):
        writer.append(difference(None, first), "boot", 100)
        monkeypatch.setattr(directory, "publish", fail)
        writer.append(difference(first, second), "boot", 101)

    with Reader(tmp_path, writer.name) as reader:
        result = reader.read(now=101)
        assert result.sample == first
        assert result.status == "storage or capture failed"
        assert len(reader.metadata()[1].buckets) == 1


@pytest.mark.parametrize("coordinated", [True, False], ids=["local", "external"])
def test_rollover_waits_for_busy_main(tmp_path: Path, coordinated: bool) -> None:
    """Another session can hold Main longer than the ordinary open retry budget."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch

    from gadren import directory

    with Recorder(tmp_path, Machine()) as local:
        first = Snapshot("local", 0, 1, 5, 100, 50, {})
        second = Snapshot("local", 1, 2, 7, 100, 50, {})
        local.append(difference(None, first), "boot", 3599)
        locked = threading.Event()
        release = threading.Event()

        def hold_main() -> None:
            with Catalog(tmp_path).open(name="gadren") as sibling:
                main = sibling.get_handle()
                # An independent client need not participate in Gadren's lock.
                with directory.editing(main) if coordinated else main.transaction():
                    locked.set()
                    release.wait(1.4)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(
                local.h, "create_handle", wraps=local.h.create_handle
            ) as create,
        ):
            holder = pool.submit(hold_main)
            try:
                assert locked.wait(5)
                local.append(difference(first, second), "boot", 3600)
            finally:
                release.set()
                holder.result(timeout=5)
            if coordinated:
                assert create.call_count == 1
            else:
                assert create.call_count > 1
        with Reader(tmp_path, local.name) as reader:
            _, state = reader.metadata()
            assert state.version == 2 and not state.gaps
            assert len(state.buckets) == 2
            assert reader.read().sample == second
            assert reader.read(1).sample == first


def test_prolonged_contention_restarts_with_an_explicit_gap(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from gyldan_core.errors import WriterBusy
    from gyldan_shared import CoreHandle

    from gadren import directory, feed

    attempts = 0

    def batches(*args: object) -> Iterator[Delivery]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            first = Snapshot("first", 0, 1, 5, 100, 50, {})
            yield difference(None, first), "boot", "test", 3599.0
            with monkeypatch.context() as blocked:
                clock = Mock(wraps=directory.time)
                clock.sleep = Mock()
                blocked.setattr(directory, "time", clock)
                busy = Mock(side_effect=WriterBusy("writer_busy", "main"))
                blocked.setattr(CoreHandle, "create_handle", busy)
                next_sample = Snapshot("first", 1, 2, 7, 100, 50, {})
                yield difference(first, next_sample), "boot", "test", 3600.0
        else:
            fresh = Snapshot("second", 0, 3, 8, 100, 50, {})
            yield difference(None, fresh), "boot", "test", 3601.0

    monkeypatch.setattr(feed, "_local", batches)
    monitor = feed.Monitor(tmp_path, Machine(metrics_only=True), count=2)
    try:
        name = monitor.start()
        monitor.thread.join(timeout=10)
        assert not monitor.thread.is_alive() and not monitor.error and attempts == 2
        with Reader(tmp_path, name) as reader:
            _, state = reader.metadata()
            assert len(state.buckets) == 2 and state.version == 2
            latest = reader.read()
            assert latest.gap and latest.gaps == 1
            assert "RotationWriterTimeout" in latest.reason
            assert latest.sample and latest.sample.epoch == "second"
            assert reader.read(1).received == 3599.0
    finally:
        monitor.close()


def test_one_session_for_parallel_monitors_and_live_readers(tmp_path: Path) -> None:
    """Three independent streams cross two rotations without reopening the database."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from unittest.mock import patch

    from gadren.catalog_index import directory
    from gadren.recording_changes import changes_for

    gate = Barrier(3, timeout=12)

    def record(host: str) -> None:
        with (
            Recorder(tmp_path, Machine(host=host, bucket=2)) as writer,
            Reader(tmp_path, writer.name) as reader,
            changes_for(reader.catalog, reader.session) as updates,
        ):
            assert reader.h is writer.h
            assert updates.read_sync(timeout=3) is not None
            previous = None
            for i in range(5):
                gate.wait()
                sample = Snapshot(host or "local", i, i + 1, 10, 100, 50, {})
                writer.append(difference(previous, sample), "boot", 100 + i)
                assert updates.read_sync(timeout=4) is not None
                assert reader.read().sample == sample
                if previous is not None:
                    assert reader.read(1).sample == previous
                previous = sample
            assert not reader.metadata()[1].gaps

    with Recorder(tmp_path, Machine(host="anchor")) as anchor:
        native = anchor._lease.session
        with (
            patch.object(Catalog, "open", side_effect=AssertionError("duplicate open")),
            changes_for(anchor.catalog) as main,
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            list(pool.map(record, ("pi", "windows", "")))
            assert main.read_sync(timeout=3) is not None
            assert len(directory(tmp_path).runs) == 4
            assert len(sessions(tmp_path)) == 4
        assert not native.is_closed()
    assert native.is_closed()


def test_shared_readers_only_observe_commits(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with (
        Recorder(tmp_path, Machine()) as writer,
        Reader(tmp_path, writer.name) as reader,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        sample = Snapshot("pi", 0, 1, 10, 100, 50, {})
        writer.append(difference(None, sample), "boot", 100)
        assert writer.data is not None
        with writer.data.transaction():
            writer.data.set(writer.state.buckets[-1].cursor, "status", "gap")
            assert pool.submit(reader.read).result(timeout=5).status == "recording"
        assert reader.read().status == "gap"
        with writer.h.transaction():
            writer.h.set(writer.session, "name", "uncommitted")
            assert pool.submit(sessions, tmp_path).result(timeout=5) == [writer.name]
        assert sessions(tmp_path) == ["uncommitted"]


def test_existing_read_only_session_drains_on_writer_start(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine()) as previous:
        pass
    with Reader(tmp_path, previous.name) as old:
        original = old._lease.session
        assert original.is_read_only()
        with Recorder(tmp_path, Machine()) as writer:
            active = writer._lease.session
            assert original is not active and original.is_read_only()
            with Reader(tmp_path, previous.name, isolated=True) as index:
                indexing = index._lease.session
                assert indexing is not active and indexing.is_read_only()
                assert index.metadata()[1].status == "stopped"
            assert indexing.is_closed()
            assert not active.is_closed()
            with Reader(tmp_path, writer.name) as current:
                assert current._lease.session is active
                assert old.metadata()[1].status == "stopped"
            assert not active.is_closed()
        assert active.is_closed()
    assert original.is_closed()


def test_abandoned_reader_releases_last_session(tmp_path: Path) -> None:
    import gc

    with Recorder(tmp_path, Machine()) as writer:
        reader = Reader(tmp_path, writer.name)
        native = reader._lease.session
    assert not native.is_closed()
    assert reader.metadata()[1].status == "stopped"
    del reader
    gc.collect()
    assert native.is_closed()
