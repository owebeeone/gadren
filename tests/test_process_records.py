"""Check the native history itself, including commits with no metric changes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gadren.model import Row, Snapshot, difference
from gadren.records import HistoryRows
from gadren.store import Machine, Reader, Recorder

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future
    from pathlib import Path

    from gyldan_shared import CoreHandle
    from pytest import MonkeyPatch

    from gadren._types import Fields
    from gadren.chart import Series
    from gadren.process_chart import Usage
    from gadren.recording_schema import View


def test_changed_properties_and_pid_reuse(tmp_path: Path) -> None:
    previous = None
    with (
        Recorder(tmp_path, Machine(bucket=3600, metrics_only=True)) as writer,
        Reader(tmp_path, writer.name) as reader,
    ):

        def step(row: Row) -> int:
            nonlocal previous
            n = 0 if not previous else previous.seq + 1
            current = Snapshot("epoch", n, n + 1, 0, 100, 50, {row.pid: row}, 2**60 + n)
            writer.append(difference(previous, current), "boot", 100 + n)
            previous = current
            assert reader.read(now=100 + n).sample == current
            assert writer.data is not None
            return writer.data.change

        birth = 2**60 + 1
        first = Row(42, birth, "original", rss=123, threads=2)
        v1 = step(first)
        first_version = writer.state.version
        h = writer.data
        assert h is not None
        [process] = h.records("Process")
        [metrics] = h.records("ProcessMetrics")
        assert process["properties"]["birth"] == {"$bigint": str(birth)}
        assert metrics["properties"] == {
            "process": {"$ref": process["id"]},
            "finished": False,
            "rss": 123,
            "threads": 2,
        }

        def changes(record: Fields) -> list[int]:
            return [v.change_number for v in h.history(record["id"])]

        step(first)
        v3 = step(Row(42, birth, "original", rss=456, threads=2))
        third_version = writer.state.version
        changed = h.changed_properties(h.version.layers[0])
        assert {k.property_name for k in changed if k.record_id == metrics["id"]} == {
            "rss"
        }
        assert changes(process) == [v1]
        v4 = step(Row(42, birth, "renamed", rss=456, threads=2))
        assert changes(metrics) == [v1, v3]
        assert changes(process) == [v1, v4]
        v5 = step(Row(42, birth, "renamed", threads=2))
        assert "rss" not in h.record(metrics["id"])["properties"]
        v6 = step(Row(42, birth + 1, "replacement"))
        assert changes(process) == [v1, v4, v6] and changes(metrics) == [v1, v3, v5, v6]
        assert h.at(v5).record(metrics["id"])["properties"]["finished"] is False
        assert h.record(metrics["id"])["properties"]["finished"] is True
        assert h.record(writer.active[42].metrics)["properties"]["finished"] is False
        assert len(h.records("Process")) == len(h.records("ProcessMetrics")) == 2
        assert reader.read().exits[42].name == "renamed"
        third = reader.read(at=third_version).sample
        assert third is not None and third.rows[42].rss == 456
        initial = reader.read(at=first_version).sample
        assert initial is not None and initial.rows[42] == first
        assert reader.read().sample == previous
        history = HistoryRows()
        for version in (
            writer.state.version,
            third_version,
            first_version,
            writer.state.version,
        ):
            selection = reader.read(at=version, history=history)
            assert selection == reader.read(at=version)
    with Reader(tmp_path, writer.name) as reader:
        assert (
            reader.read().sample == previous and reader.read().exits[42].birth == birth
        )


def test_unknown_identity_reconnect_and_reboot(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine()) as w, Reader(tmp_path, w.name) as reader:

        def sample(epoch: str) -> Snapshot:
            return Snapshot(
                epoch,
                0,
                1,
                0,
                100,
                90,
                {3: Row(3, 0, "uncertain"), 4: Row(4, 55, "known")},
            )

        w.append(difference(None, sample("first")), "boot")
        reader.read()
        w.mark("disconnect")
        w.append(difference(None, sample("second")), "boot")
        assert w.data is not None
        assert len(w.data.records("Process")) == 3
        w.mark("reboot")
        w.append(difference(None, sample("third")), "new")
        assert len(w.data.records("Process")) == 5
        assert (
            sum(m["properties"]["finished"] for m in w.data.records("ProcessMetrics"))
            == 3
        )
        view = reader.read()
        assert view.sample == sample("third") and view.gap and not view.exits


def test_sibling_buckets_and_active_readers(tmp_path: Path) -> None:
    import asyncio
    import time
    from contextlib import aclosing

    from gyldan_core import graph

    async def check() -> None:
        now = int(time.time())
        with (
            Recorder(tmp_path, Machine(bucket=1, age=60, metrics_only=True)) as w,
            Reader(tmp_path, w.name) as a,
            Reader(tmp_path, w.name) as b,
        ):
            rows = {6: Row(6, 2, "stable", rss=1234)}
            start = Snapshot("e", 0, 1, 0, 100, 50, rows, cpu_per_core=(0.0, 100.0))
            w.append(difference(None, start), "boot", now - 2)
            first = w.state.buckets[0]
            async with aclosing(a.watch()) as left, aclosing(b.watch()) as right:

                async def pair() -> tuple[View, View]:
                    first_view, second_view = await asyncio.wait_for(
                        asyncio.gather(anext(left), anext(right)), 5
                    )
                    return first_view, second_view

                old = await pair()
                assert all(v.sample == start for v in old)
                original = a.data
                assert original is not None
                pin = original.snapshot(committed=True)
                assert original.get_parent_ids() == (w.h.get_id(),)
                for concept in (
                    "Sample",
                    "Process",
                    "ProcessMetrics",
                    "Machine",
                    "Session",
                    "Folder",
                    "FolderEntry",
                    "Bucket",
                ):
                    assert w.h.concept_id(concept) == pin.concept_id(concept)
                buckets = graph.Selection((graph.Rule("all", graph.Scan("Bucket")),))
                assert set(graph.evaluate(pin, buckets).records) == {first.entry}
                second = Snapshot("e", 1, 2, 0, 100, 50, rows, cpu_per_core=(0.0, 42.5))
                w.append(difference(start, second), "boot", now - 1)
                views = await pair()
                assert all(v.sample == second for v in views)
                current = w.state.buckets[-1]
                assert first.handle != current.handle
                assert w.data is not None
                assert w.data.get_parent_ids() == (w.h.get_id(),)
                for concept in ("Sample", "Process", "ProcessMetrics"):
                    assert not w.h.records(concept)
                    assert len(w.data.records(concept)) == 1

                # Both live overlays see newer folder entries, while a pinned
                # snapshot retains the exact directory it originally saw.
                def directory(handle: CoreHandle) -> set[str]:
                    folder = handle.record(w.state.directory)
                    assert folder["properties"]["name"] == "History"
                    return {
                        item["value"]["$ref"] for item in folder["keyed"]["entries"]
                    }

                assert set(
                    graph.evaluate(original.snapshot(committed=True), buckets).records
                ) == {first.entry, current.entry}
                assert set(graph.evaluate(pin, buckets).records) == {first.entry}
                assert directory(pin) == {first.entry}
                assert directory(original.snapshot(committed=True)) == {
                    first.entry,
                    current.entry,
                }
                assert directory(w.data.snapshot(committed=True)) == {
                    first.entry,
                    current.entry,
                }
                assert original.record(first.sample)["properties"]["seq"] == 0
                assert (
                    w.data.records("Process")[0]["id"]
                    != pin.records("Process")[0]["id"]
                )
                assert (
                    w.data.records("Process")[0]["properties"]["observed_at"] == now - 2
                )
                assert a.read(offset=1).sample == start
                previous = b.before((now - 1, "", 0), now)
                assert previous is not None and previous.sample == start
                assert len(w.h.record(w.state.directory)["keyed"]["entries"]) == 2
                # A directory-only change must refresh both live subscriptions.
                with w.h.transaction():
                    w.h.remove_from_folder(w.state.directory, first.entry)
                assert all(v.sample == second for v in await pair())
                assert all(r.read(at=first.first).sample is None for r in (a, b))
                assert directory(w.data.snapshot(committed=True)) == {current.entry}
                assert directory(pin) == {first.entry}
                assert pin.record(first.sample)["properties"]["seq"] == 0
                assert all(
                    r.data is not None and r.data.get_id() == current.handle
                    for r in (a, b)
                )
        with Reader(tmp_path, w.name) as reader:
            assert reader.read().sample == second
            assert reader.read(1).sample is None
            assert (
                reader.h.record(current.entry)["properties"]["handle_id"]
                == current.handle
            )

    asyncio.run(check())


def test_retirement_and_boundary_replacement(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine(bucket=10, age=10, metrics_only=True)) as w:
        prev = None
        for i in range(3):
            snap = Snapshot(
                "run", i, i + 1, 0, 100, 40, {2: Row(2, 100 + i, "task", rss=500 + i)}
            )
            w.append(difference(prev, snap), "boot", (100, 119, 120)[i])
            prev = snap
        assert len(w.state.buckets) == 2
        assert w.data is not None
        timestamps = {
            item["properties"]["birth"]["$bigint"]: item["properties"]["observed_at"]
            for item in w.data.records("Process")
        }
        assert timestamps == {"101": 119, "102": 120}
        assert {
            m["properties"]["rss"]: m["properties"]["finished"]
            for m in w.data.records("ProcessMetrics")
        } == {501: True, 502: False}
        directory = w.h.record(w.state.directory)
        assert len(directory["keyed"]["entries"]) == 2
        with Reader(tmp_path, w.name) as reader:
            latest = reader.read(now=120)
            assert latest.sample == snap and latest.exits[2].birth == 101
            previous = reader.read(1, now=120).sample
            assert previous is not None and previous.rows[2].birth == 101
            assert reader.read(2, now=120).sample is None


def test_lost_directory_commit_does_not_duplicate_data(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    with (
        Recorder(tmp_path, Machine(bucket=10)) as w,
        Reader(tmp_path, w.name) as reader,
    ):

        def interrupted() -> None:
            assert w.data is not None
            assert w.data.change == 1
            assert reader.read().sample is None
            raise OSError("interrupted between commits")

        monkeypatch.setattr(w.h, "transaction", interrupted)
        snap = Snapshot("run", 0, 1, 0, 100, 40, {2: Row(2, 100, "task")})
        w.append(difference(None, snap), "boot", 100)
        assert reader.read().sample == snap
        assert w.data is not None
        assert w.data.change == 1 and len(w.data.records("Process")) == 1
        assert len(tuple(w.h.iterator())) == 2


def test_finished_metrics_keep_last_values_and_leave_active_query(
    tmp_path: Path,
) -> None:
    from gyldan_core import Condition, PropertyType, PropertyValue, graph
    from gyldan_core import Test as Predicate

    active = graph.Selection(
        (
            graph.Rule(
                "match",
                graph.Scan(
                    "ProcessMetrics",
                    Condition.leaf(
                        "finished",
                        Predicate.equals(PropertyValue(False, PropertyType.BOOLEAN)),
                    ),
                ),
            ),
        )
    )
    with Recorder(tmp_path, Machine()) as writer:
        row = Row(42, 123, "original", cpu=33.2, rss=125)
        first = Snapshot("run", 0, 1, 0, 100, 50, {42: row})
        last = Snapshot("run", 1, 2, 0, 100, 50, {})
        writer.append(difference(None, first), "boot", 100)
        handle = writer.data
        identity = writer.active[42]
        assert handle is not None
        before = handle.snapshot(committed=True)
        writer.append(difference(first, last), "boot", 101)
        after = handle.snapshot(committed=True)
        assert set(graph.evaluate(before, active).records) == {identity.metrics}
        assert not graph.evaluate(after, active).records
        assert after.record(identity.process)["properties"]["closed_at"] == 101
        assert after.record(identity.metrics)["properties"] == {
            "process": {"$ref": identity.process},
            "finished": True,
            "cpu": 33.2,
            "rss": 125,
        }
        assert len(handle.records("ProcessMetrics")) == 1


def test_cpu_list_tracks_logical_processors_and_retains_history(tmp_path: Path) -> None:
    # A CPU may go offline, or the source may stop reporting per-CPU data.
    readings = ((1.5, 99.0, 0.0), (1.5, 42.0), (), (45.0,))
    with Recorder(tmp_path, Machine()) as w:
        previous = None
        for n, values in enumerate(readings):
            current = Snapshot("e", n, n + 1, 32, 100, 50, {}, cpu_per_core=values)
            w.append(difference(previous, current), "boot", 100 + n)
            assert w.data is not None
            [record] = w.data.records("Sample")
            assert record["keyed"].get("cpu_per_core", []) == [
                {"key": i, "value": value} for i, value in enumerate(values)
            ]
            previous = current
        name = w.name
    with Reader(tmp_path, name) as reader:
        for offset, values in enumerate(reversed(readings)):
            sample = reader.read(offset, system_only=True).sample
            assert sample is not None
            assert sample.cpu == 32 and sample.cpu_per_core == values


def test_inspector_trends_follow_lifetime_and_selected_sample(tmp_path: Path) -> None:
    from queue import Queue

    from gadren.live import Live
    from gadren.process_chart import ProcessTrend
    from gadren.timeline import HistoryWorker

    with (
        Recorder(tmp_path, Machine(bucket=5, metrics_only=True)) as writer,
        Reader(tmp_path, writer.name, charts=True) as reader,
    ):
        previous = None
        versions = []
        pid = 42
        for i, (birth, usage, resident) in enumerate(
            (
                (1, 59, 10),
                (2, None, 20),
                (2, 133, 30),
                (2, 133, 30),
                (2, 0, None),
                (2, 203, 50),
                (3, None, 60),
                (3, 100, 70),
            )
        ):
            row = Row(pid, birth, "same name", cpu=usage, rss=resident)
            current = Snapshot("epoch", i, i + 1, 0, 100, 50, {pid: row})
            writer.append(difference(previous, current), "boot", 100 + i)
            versions.append(writer.state.version)
            previous = current

        callbacks: Queue[tuple[Callable[[Future[Usage]], None], Future[Usage]]] = (
            Queue()
        )
        worker = HistoryWorker(Live(tmp_path, writer.name), lambda _: None)
        trend = ProcessTrend(
            worker, lambda f: lambda result: callbacks.put((f, result)), lambda: None
        )

        def charts(index: int, ended: bool = False) -> tuple[Series, Series]:
            view = reader.read(at=versions[index])
            assert view.sample is not None
            item = (view.exits if ended else view.sample.rows)[pid]
            pair = trend.series(view, item, ended)
            if trend.pending:
                fn, future = callbacks.get(timeout=5)
                fn(future)
                pair = trend.series(view, item, ended)
            assert not trend.failed and not trend.pending
            return pair

        try:
            cpu, rss = charts(6, ended=True)
            assert cpu.times == rss.times == (101, 102, 103, 104, 105)
            assert cpu.values == (None, 133, 133, 0, 203)
            assert rss.values == (20, 30, 30, None, 50)
            assert cpu.maximum == 300
            cpu, rss = charts(3)
            assert cpu.times[-1] == 103 and cpu.maximum == 200
            assert rss.values == (20, 30, 30)
            cpu, rss = charts(7)
            assert cpu.values == (None, 100) and cpu.maximum == 100
            assert rss.values == (60, 70)
        finally:
            trend.cancel()
            worker.close()


def test_reparenting_and_group_changes_are_metadata(tmp_path: Path) -> None:
    import io

    from gadren.protocol import receive, send

    prior = None
    with Recorder(tmp_path, Machine(metrics_only=True)) as w:
        for seq, (ppid, pgid) in enumerate(((0, 9), (1, 9), (1, 15), (1, 15))):
            item = Row(15, 3, "worker", ppid=ppid, pgid=pgid, uid=20)
            sample = Snapshot("e", seq, seq + 1, 0, 10, 5, {15: item})
            batch = difference(prior, sample)
            old = io.BytesIO()
            send(old, batch, relations=False)
            legacy = receive(io.BytesIO(old.getvalue()))
            assert not legacy.changes
            if not seq:
                assert legacy.adds == [Row(15, 3, "worker", uid=20)]
            w.append(batch, "boot", 100 + seq)
            prior = sample
        assert w.data is not None
        [process] = w.data.records("Process")
        [metrics] = w.data.records("ProcessMetrics")
        assert len(list(w.data.history(process["id"]))) == 3
        assert len(list(w.data.history(metrics["id"]))) == 1
        assert not {"ppid", "pgid"}.intersection(metrics["properties"])
        assert process["properties"]["ppid"] == 1
        assert process["properties"]["pgid"] == 15


def test_process_windows_use_elapsed_time_across_recordings(tmp_path: Path) -> None:
    from queue import Queue
    from threading import Event

    from gadren.live import Live
    from gadren.process_chart import ProcessTrend
    from gadren.timeline import HistoryWorker

    def record(boot: str, stamps: list[float]) -> str:
        with Recorder(tmp_path, Machine(metrics_only=True)) as writer:
            previous = None
            for seq, stamp in enumerate(stamps):
                item = Row(
                    9, 42, "worker", cpu=seq, rss=100 + seq, disk_read_bytes=200 * seq
                )
                current = Snapshot(
                    "epoch", seq, (seq + 1) * 10**9, 0, 100, 50, {9: item}
                )
                writer.append(difference(previous, current), boot, stamp)
                previous = current
            return writer.name

    record("previous-boot", [5, 10])
    old = record("boot", [100, 400, 999])
    # More than sixty samples fit in one minute. Include exact time boundaries.
    recent = [4000 - i * 0.5 for i in range(120, -1, -1)]
    name = record("boot", [1000, 3399, 3400] + recent)
    live = Live(tmp_path, name)
    live.timeline._load("", Event())
    callbacks: Queue[tuple[Callable[[Future[Usage]], None], Future[Usage]]] = Queue()
    worker = HistoryWorker(live, lambda _: None)
    trend = ProcessTrend(
        worker, lambda f: lambda result: callbacks.put((f, result)), lambda: None
    )

    def lines(view: View, seconds: int) -> dict[str, Series]:
        assert view.sample is not None
        for _ in range(10):
            result = trend.series(
                view, view.sample.rows[9], False, seconds=seconds, expanded=True
            )
            if not trend.pending:
                assert not trend.failed and not trend.progress
                return result
            assert trend.progress
            fn, future = callbacks.get(timeout=8)
            fn(future)
        raise AssertionError("backfill did not finish")

    try:
        with Reader(tmp_path, name, charts=True) as reader:
            view = reader.read()
            assert lines(view, 60)["cpu"].times == tuple(recent)
            assert lines(view, 600)["rss"].times == (3400, *recent)
            assert lines(view, 3600)["cpu"].times == (
                400,
                999,
                1000,
                3399,
                3400,
                *recent,
            )
            full = lines(view, 0)
            assert full["cpu"].times == (100, 400, 999, 1000, 3399, 3400, *recent)
            assert full["rss"].cuts == (3,)
            assert [p[1] for p in full["cpu"].targets[:4]] == [old, old, old, name]
            assert full["disk_read_bytes"].values[:5] == (None, 200, 200, None, 200)
            assert lines(reader.read(offset=1), 60)["cpu"].times == tuple(recent[:-1])
    finally:
        trend.cancel()
        worker.close()
