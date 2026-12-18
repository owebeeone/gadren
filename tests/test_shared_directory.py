"""Two independent monitors publish through one catalog and schema."""

from __future__ import annotations

import asyncio
import multiprocessing
from contextlib import aclosing
from typing import TYPE_CHECKING

import pytest

from gadren.model import Snapshot, difference
from gadren.store import Catalog, Machine, Reader, Recorder, sessions

if TYPE_CHECKING:
    from multiprocessing.synchronize import Barrier
    from pathlib import Path

    from pytest import MonkeyPatch


def _record(root: Path, host: str, gate: Barrier) -> None:
    gate.wait(15)
    with Recorder(root, Machine(host=host, bucket=2)) as rec:
        previous = None
        for seq in range(4):
            gate.wait(15)
            sample = Snapshot(host, seq, seq + 1, 10, 100, 50, {})
            rec.append(difference(previous, sample), "boot", 100 + seq)
            previous = sample


def test_concurrent_creation_and_rotation(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    gate = ctx.Barrier(2)
    hosts = {"pi", "windows"}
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
    assert len(names) == 2
    seen = set()
    for name in names:
        with Reader(tmp_path, name, charts=True) as reader:
            machine, state = reader.metadata()
            seen.add(machine.host)
            assert len(state.buckets) == 2
            assert state.status == "stopped" and not state.gaps
            assert (
                reader.h.record(state.directory)["properties"]["name"] == machine.host
            )
            assert not reader.h.records("Session")
            assert len(list(reader.h.iterator())) == 5
            for i in range(4):
                view = reader.read(i)
                assert view.sample is not None
                assert (view.sample.epoch, view.sample.seq) == (machine.host, 3 - i)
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
