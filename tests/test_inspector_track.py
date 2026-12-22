"""Inspector and process graph navigation on a real recording with two observation windows."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


def test_inspector_track(tmp_path: Path) -> None:
    run_track(tmp_path, "inspector")


def test_process_graph_track(tmp_path: Path) -> None:
    run_track(tmp_path, "graph")


def run_track(tmp_path: Path, panel: str) -> None:
    subprocess.run(
        [sys.executable, __file__, str(tmp_path), panel],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        check=True,
        timeout=25,
    )


def exercise(root: Path, panel: str) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QSlider, QStyle, QStyleOptionSlider
    from qt_page import Page

    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.panel_state import _state, inspect_link
    from gadren.store import Machine, Recorder, View

    start = time.time() - 8
    machine = Machine(metrics_only=True, interval_ms=10000)
    original = Row(2345, 8, "Worker", None, 128)
    replacement = Row(2345, 12, "Next", None, 4096)

    def sample(seq: int, row: Row | None) -> Snapshot:
        return Snapshot("epoch", seq, seq + 1, 1, 1000, 200, {2345: row} if row else {})

    # The first recording stops with the worker still running.
    with Recorder(root, machine) as prior:
        last = None
        for i in range(3):
            view = sample(i, original if i else None)
            prior.append(difference(last, view), "boot", start + i)
            last = view
    with Recorder(root, machine) as rec:
        last = None
        for i in range(5):
            view = sample(i, original if i >= 2 else None)
            rec.append(difference(last, view), "boot", start + 3 + i)
            last = view

        with mounted(root, rec.name) as (desk, native, source):
            desk.host.module.run(native, desk.host, 0.4)

            def wait(condition: Callable[[], object]) -> None:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    desk.host.tick()
                    QApplication.processEvents()
                    assert not desk.errors, desk.errors
                    if condition():
                        return
                    time.sleep(0.01)
                raise AssertionError(f"{panel} did not reach the requested sample")

            identity = ("boot", 2345, 8)
            wait(lambda: source.timeline.ready and isinstance(source.latest, View))
            current = source.latest
            assert isinstance(current, View)
            desk.open(inspect_link(original, current, source.name))
            tab = list(desk.sessions.values())[-1]
            page = Page(tab)
            wait(
                lambda: (
                    page.has("timeline")
                    and not source.timeline.process_track(identity, current).pending
                )
            )
            track = source.timeline.process_track(identity, current)
            assert track.runs == ((1, 2), (5, 7)) and not track.exits, track
            heading = "process"
            if panel == "graph":
                page.click("open-metrics")
                tab = list(desk.sessions.values())[-1]
                page = Page(tab)
                wait(lambda: page.has("detail-plot") and page.has("timeline"))
                heading = "metric"
            slider = page.control("timeline")
            assert isinstance(slider, QSlider)
            slider.window().show()
            wait(lambda: slider.isVisible() and slider.width() > 80)
            state = _state(tab)

            def at(index: int) -> bool:
                v = state.history or state.latest
                return bool(
                    isinstance(v, View)
                    and not state.loading
                    and v.received == start + index
                    and slider.value() == index + slider.minimum()
                    and page.has(heading)
                )

            # The last good reading remains selected after an observed exit.
            next_sample = sample(5, replacement)
            rec.append(difference(last, next_sample), "boot", start + 8)
            # The committed history check can temporarily replace the
            # panel with its loading view. Reacquire the mounted control.
            wait(lambda: page.has("confirmed-exit") and page.has("timeline"))
            slider = page.control("timeline")
            assert isinstance(slider, QSlider)
            wait(
                lambda: slider.minimum() == -8 and at(7) and page.has("confirmed-exit")
            )
            assert not page.control("step-forward").isEnabled()
            assert not page.has("force") and "Worker" in page.control(heading).text()
            assert source.timeline.process_track(identity, current).exits == (8,)
            if path := os.environ.get("GADREN_TRACK_PREVIEW"):
                host = slider.parentWidget()
                assert host and host.grab().save(path)
            page.click("step-back")
            wait(lambda: at(6))
            page.click("step-back")
            wait(lambda: at(5))
            page.click("step-back")
            wait(lambda: at(2))
            QTest.keyClick(slider, Qt.Key.Key_Right)
            wait(lambda: at(5))

            def drag(index: int) -> None:
                option = QStyleOptionSlider()
                slider.initStyleOption(option)
                handle = slider.style().subControlRect(
                    QStyle.ComplexControl.CC_Slider,
                    option,
                    QStyle.SubControl.SC_SliderHandle,
                    slider,
                )
                point = QPoint(
                    round(
                        handle.width() / 2
                        + (slider.width() - handle.width()) * index / 8
                    ),
                    handle.center().y(),
                )
                QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=handle.center())
                QTest.mouseMove(slider, point)
                QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=point)

            drag(3)
            wait(lambda: at(2))
            drag(4)
            wait(lambda: at(5))
            drag(0)
            wait(lambda: at(1))
            assert not page.control("step-back").isEnabled()
            drag(8)
            wait(lambda: at(7))
            assert not page.has("absent")
            assert (
                source.latest
                and isinstance(source.latest, View)
                and source.latest.sample
            )
            assert source.latest.sample.rows[2345] == replacement


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), sys.argv[2])


def test_track_boundaries(tmp_path: Path) -> None:
    from threading import Event

    from gadren.availability import read_track
    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder
    from gadren.timeline import positions

    # Equal receipt times cannot decide when the row first appeared. The
    # indexed property change identifies it. A reboot is not a confirmed exit.
    worker = Row(9, 11, "Same ID")
    with Recorder(tmp_path, Machine(metrics_only=True, bucket=10)) as rec:
        empty = Snapshot("one", 0, 1, 1, 100, 10, {})
        first = Snapshot("one", 1, 2, 1, 100, 10, {9: worker})
        latest = Snapshot("two", 0, 3, 1, 100, 10, {9: worker})
        rec.append(difference(None, empty), "a", 100)
        rec.append(difference(empty, first), "a", 100)
        rec.append(difference(None, latest), "b", 101)
        # A confirmed exit on the first sample of the next handle has no
        # observation inside that handle, only an exit tick.
        rec.append(difference(latest, Snapshot("two", 1, 4, 1, 100, 10, {})), "b", 110)
    points, skipped, _ = positions(tmp_path, "", Event())
    assert not skipped
    points.sort()
    prior = read_track(tmp_path, points, ("a", 9, 11), Event())
    assert prior.runs == ((1, 1),) and not prior.exits
    current = read_track(tmp_path, points, ("b", 9, 11), Event())
    assert current.runs == ((2, 2),) and current.exits == (3,)
    shortened = current.trim(2)
    assert shortened.runs == ((0, 0),) and shortened.exits == (1,)
    assert shortened.nearest(1) == 0 and shortened.nearest(1, 1) is None


def test_windows_process_history_skips_earlier_recordings(tmp_path: Path) -> None:
    from threading import Event

    import msgspec
    import pytest

    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder, View
    from gadren.timeline import Timeline

    if sys.platform != "win32":
        pytest.skip("Local Windows FILETIME identities")
    start = 1_797_000_000
    boot = str(start - 3600)
    birth = (start + 11_644_473_600) * 10_000_000
    identity = boot, 9, birth
    row = Row(9, birth, "worker")
    machine = Machine(metrics_only=True)
    sample = Snapshot("e", 0, 1, 1, 100, 10, {9: row}, start * 10**9)
    earlier = msgspec.structs.replace(
        sample,
        rows={9: Row(9, birth - 100_000_000, "previous")},
        wall=(start - 1) * 10**9,
    )
    sample = msgspec.structs.replace(sample, seq=1, clock=2)
    with Recorder(tmp_path, machine) as rec:
        rec.append(difference(None, earlier), boot, start - 1)
        rec.append(difference(earlier, sample), boot, start)
    view = View(
        machine,
        "stopped",
        sample,
        version=2,
        received=start,
        recording=rec.name,
        boot=boot,
    )
    done = Event()
    timeline = Timeline(tmp_path, done.set)
    timeline.ready = True
    # Opening the missing earlier recording would mark the track partial.
    timeline.points = [
        (start - 60, "missing", 1),
        (start - 1, rec.name, 1),
        (start, rec.name, 2),
    ]
    try:
        assert timeline.process_points(view, 0, identity) == timeline.points[2:]
        timeline.process_track(identity, view)
        for _ in range(3):
            assert done.wait(5)
            done.clear()
            track = timeline.process_track(identity, view)
            if not track.pending:
                break
        assert not track.pending and not track.partial and track.runs == ((2, 2),)
        remote = msgspec.structs.replace(view, machine=Machine(host="remote"))
        assert timeline.process_points(remote, 0, identity) == timeline.points
        assert timeline.process_points(view, 0, (boot, 9, 0)) == timeline.points
        assert (
            timeline.process_points(view, 0, (boot, 9, birth + 10**9))
            == timeline.points
        )
    finally:
        timeline.close()


def test_index_ahead_of_delivery(tmp_path: Path) -> None:
    from threading import Event

    from gadren.availability import Track
    from gadren.history import position
    from gadren.model import Snapshot
    from gadren.store import Machine, View
    from gadren.timeline import Timeline

    timeline = Timeline(tmp_path, Event().set)
    first = View(
        Machine(),
        "recording",
        Snapshot("a", 0, 1, 1, 1, 1, {}),
        version=1,
        received=10,
        commit_id="first",
    )
    second = View(
        Machine(),
        "recording",
        Snapshot("a", 1, 2, 1, 1, 1, {}),
        version=2,
        received=11,
        previous=1,
        commit_id="second",
    )
    timeline.last = first
    timeline.ready = True
    timeline.points = [position(first), position(second)]
    timeline.observe(second)
    assert timeline.scale(position(second), None) == (1, 0)
    assert Track(((0, 1),), (2,)).through(0) == Track(((0, 0),))
    timeline.close()
