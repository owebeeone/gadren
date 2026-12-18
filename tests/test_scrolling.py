"""Exercise native scrolling with synthetic identities and a real Gyldan watch."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import QSlider

    from gadren.model import Snapshot


def test_continuous_scroll(tmp_path: Path) -> None:
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        check=True,
        timeout=30,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
    )


def exercise(root: Path) -> None:
    from qt_page import Page

    from gadren.chart import Series
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, SystemIO, difference
    from gadren.panel_state import LIST, _state
    from gadren.store import Machine, Recorder, View

    def plotted(panel: Page, key: str) -> Series:
        value = panel.control(key).series
        assert isinstance(value, Series)
        return value

    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication,
        QLabel,
        QMenu,
        QPushButton,
        QSlider,
        QStyle,
        QStyleOptionSlider,
    )

    def sample(seq: int, count: int) -> Snapshot:
        rows = {
            i: Row(
                i,
                i + 10000,
                ("First" if i % 2 else "Second") + str(i),
                (2000 - i) / 10 if i < 1945 else None,
                i * 1024 + seq,
                disk_read_bytes=seq * 1024 if i == 1000 else None,
                disk_written_bytes=seq * 2048 if i == 1000 else None,
            )
            for i in range(1000, 1000 + count)
        }
        return Snapshot(
            "epoch",
            seq,
            (seq + 1) * 10**9,
            13,
            100,
            45,
            rows,
            cpu_per_core=tuple(float(i + seq) for i in range(12)),
            system_io=SystemIO(
                disk_read_bytes=seq * 5000, network_bytes_sent=seq * 100
            ),
        )

    with Recorder(root, Machine(metrics_only=True)) as writer:
        first = sample(0, 945)
        writer.append(difference(None, first), "boot")
        prefs = root / "test-appearance.json"
        with mounted(root, writer.name, preferences=prefs) as (
            desk,
            native,
            _,
        ):
            desk.host.module.run(native, desk.host, 1.0)
            page = Page(next(iter(desk.sessions.values())))
            table = page.table

            def pump() -> None:
                desk.host.tick()
                QApplication.processEvents()

            def position() -> float:
                return table.verticalScrollBar().value()

            def wait_for(condition: Callable[[], object]) -> None:
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    pump()
                    if condition():
                        return
                    time.sleep(0.02)
                raise AssertionError("provider did not deliver the expected update")

            def launch(label: str) -> None:
                def choose() -> None:
                    popup = QApplication.activePopupWidget()
                    assert isinstance(popup, QMenu)
                    action = next(
                        (a for a in popup.actions() if a.text() == label), None
                    )
                    if action:
                        QTest.mouseClick(
                            popup,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier,
                            popup.actionGeometry(action).center(),
                        )
                    else:
                        popup.close()

                QTimer.singleShot(75, choose)
                desk.host.popup()

            table.window().show()
            pump()

            def pages() -> list[Page]:
                return [
                    Page(tab)
                    for tab in desk.sessions.values()
                    if tab.tool_id == LIST and Page(tab).has("results")
                ]

            def history(pane: Page) -> QSlider:
                control = pane.widget.findChild(QSlider, "timeline")
                assert control is not None
                return control

            def check_bar(page: Page) -> None:
                table = page.table
                bar = table.verticalScrollBar()
                style = bar.styleSheet()
                assert bar.width() == 10 and "border-radius:4px" in style
                assert (
                    page.table.appearance.palette.border in style
                    and page.table.appearance.palette.faint in style
                )
                assert (
                    table.model().index(0, 0).data(Qt.ItemDataRole.TextAlignmentRole)
                    & Qt.AlignmentFlag.AlignRight
                )

            check_bar(page)
            launch("Process List")
            assert len(desk.workbench.presentation.regions) == 2
            wait_for(
                lambda: (
                    len(pages()) == 2
                    and all(
                        v.widget.width() > 420 and v.widget.width() < 680
                        for v in pages()
                    )
                )
            )
            launch("Settings")
            wait_for(lambda: any("dark" in v.items for v in desk.host.views.values()))
            settings = next(v for v in desk.host.views.values() if "dark" in v.items)
            settings.invoke("dark")
            wait_for(
                lambda: (
                    len(pages()) == 2
                    and all(v.table.appearance.theme == "dark" for v in pages())
                )
            )

            import json

            assert json.loads(prefs.read_text())["theme"] == "dark"

            def table_size() -> tuple[int, int]:
                visible = next(
                    v
                    for v in pages()
                    if v.table.data is not None and (v.table.isVisible())
                )
                return visible.table.font().pixelSize(), visible.table.rowHeight(0)

            initial = table_size()
            change = settings.mount.tab.read(desk.keys.SET_APPEARANCE)
            change(font_scale=11)
            wait_for(lambda: table_size()[0] > initial[0])
            change(zoom=1.2)
            wait_for(lambda: table_size()[1] > initial[1])
            before = history(page).minimumHeight()
            change(zoom=1.5, font_scale=15)
            wait_for(lambda: all(v.table.appearance.zoom == 1.5 for v in pages()))
            wait_for(lambda: history(page).minimumHeight() > before)
            assert initial[0] <= table_size()[0] < 29
            change(zoom=1.0, font_scale=10)
            wait_for(lambda: table_size() == initial)
            desk.close(settings.mount.tab.id)
            wait_for(
                lambda: len(pages()) == 2 and all(v.table is not None for v in pages())
            )
            page, peer = sorted(pages(), key=lambda v: v.tab.id)
            page.table.window().resize(910, 660)
            wait_for(lambda: all(410 < v.widget.width() < 460 for v in pages()))
            pump()
            for v in pages():
                t = v.table
                assert v.table.appearance.palette.link in history(v).styleSheet()
                assert t.isVisible()
                assert (
                    t.columnViewportPosition(t.model().columnCount() - 1)
                    + t.columnWidth(t.model().columnCount() - 1)
                    == t.viewport().width()
                )
                assert t.model().index(0, 0).data() == "1000"
                assert t.model().index(0, 1).data() == "Second1000"
                assert t.model().index(0, 2).data() == "100.0"
                assert t.model().index(0, 3).data() == "1.0"
            assert (
                page.table.mapToGlobal(QPoint(page.table.width(), 0)).x()
                < peer.table.mapToGlobal(QPoint(0, 0)).x()
            )
            for v in pages():
                assert v.table.data.fields[:4] == ("pid", "name", "cpu", "rss")
                assert v.table.data.text(0, 0) == "1000"
                assert v.table.data.text(0, 1) == "Second1000"
            check_bar(page)
            narrow = [table.columnWidth(i) for i in range(table.model().columnCount())]
            for key, pid in (
                ("rss", 1944),
                ("name", 1001),
                ("pid", 1000),
                ("cpu", 1000),
            ):
                page.sort(key)
                wait_for(lambda: page.table.data.order[1] == key)  # noqa: B023 - synchronous wait
                assert page.table.data.rows[0].pid == pid
                assert peer.table.data.order[1] == "cpu"
            table = page.table
            assert (
                len(table.data.rows) == 945
                and len(page.widget.findChildren(QPushButton)) < 30
            )
            bar = table.verticalScrollBar()
            table.window().show()
            pump()
            assert (
                table.model().rowCount() == 945
                and bar.isVisible()
                and bar.maximum() > 0
            )
            point = QPoint(25, 25)
            wheel = QWheelEvent(
                point,
                table.viewport().mapToGlobal(point),
                QPoint(),
                QPoint(0, -120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.ScrollUpdate,
                False,
            )
            QApplication.sendEvent(table.viewport(), wheel)
            wait_for(lambda: position() > 0)
            bar.setValue(bar.maximum() // 2)
            pump()
            offset = position()
            second = sample(1, 951)
            writer.append(difference(first, second), "boot")
            wait_for(lambda: table.data.view.sample.seq == 1)
            assert len(table.data.rows) == 951 and position() == offset
            bar.setValue(bar.maximum())
            pump()
            assert table.rowAt(table.viewport().height() - 1) == 950
            page.type_text("filter", "First")
            wait_for(lambda: len(table.data.rows) == 475)
            assert position() == 0
            assert len(peer.table.data.rows) == 951 and peer.table.data.order[0] == ""
            assert peer.table.verticalScrollBar().value() == 0
            desk.close(peer.tab.id)
            wait_for(
                lambda: (
                    len(desk.workbench.presentation.regions) == 1
                    and pages()[0].widget.width() > 850
                )
            )
            page = pages()[0]
            table = page.table
            wait_for(lambda: page.table.model().columnCount() > len(narrow))
            wide = [table.columnWidth(i) for i in range(table.model().columnCount())]
            assert wide[0] == narrow[0] and wide[2] == narrow[2] and wide[1] > wide[0]

            def scroll_to(fraction: float) -> None:
                table.hbar.setValue(round(fraction * table.hbar.maximum()))
                pump()

            scroll_to(1)
            assert table.data.fields[:2] == ("pid", "name")
            assert table.data.fields[-1] == "gpu_time_ns"
            assert table.horizontalHeader().isVisible()
            page.sort("gpu_time_ns")
            wait_for(lambda: table.data.order[1] == "gpu_time_ns")
            scroll_to(0)
            assert table.data.fields[2] == "cpu"
            bar = table.verticalScrollBar()
            page.sort("pid")
            page.sort("pid")
            wait_for(lambda: table.data.rows[0].pid == 1949)
            table.window().resize(780, 530)
            wait_for(lambda: page.widget.width() < 820)
            pump()
            bar.setSliderPosition(bar.maximum())
            pump()
            last = table.model().index(474, 0)
            box = table.visualRect(last)
            assert box.intersects(table.viewport().rect())
            assert table.indexAt(box.center()) == last
            QTest.mousePress(
                table.viewport(),
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                box.center(),
            )
            # Reuse the PID during a click. The replacement must not be selected.
            third = sample(2, 951)
            third.rows[1001] = Row(1001, 90000, "First replacement")
            writer.append(difference(second, third), "boot")
            wait_for(lambda: table.data.view.sample.seq == 2)
            assert table.data.rows[-1].birth == 90000
            QTest.mouseRelease(
                table.viewport(),
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                box.center(),
            )
            wait_for(lambda: len(desk.sessions) == 2)
            tab = list(desk.sessions.values())[-1]
            assert tab.params["pid"] == 1001 and tab.params["birth"] == 11001
            desk.close(tab.id)
            wait_for(lambda: len(pages()) == 1)
            page = pages()[0]

            slider = history(page)
            row = slider.parentWidget()
            assert row is not None and row.height() == row.sizeHint().height()
            previous = row.findChild(QPushButton, "step-back")
            following = row.findChild(QPushButton, "step-forward")
            distance = row.findChild(QLabel, "distance")
            assert previous and following and distance

            def move(back: int) -> None:
                QTest.keyClick(slider, Qt.Key.Key_Left if back else Qt.Key.Key_End)

            wait_for(lambda: slider.minimum() == -2 and slider.value() == 0)
            assert previous.text() == "‹" and following.text() == "›"
            assert not following.isEnabled() and previous.isEnabled()
            assert slider.maximum() == 0 and distance.text() == "Current"
            assert slider.isVisible() and slider.width() > 100
            assert (
                len(plotted(page, "cpu-chart").values)
                == len(plotted(page, "mem-chart").values)
                == 3
            )
            assert plotted(page, "mem-chart").values[-1] == 55
            QTest.mouseClick(previous, Qt.MouseButton.LeftButton)
            wait_for(lambda: page.table.data.view.sample.seq == 1)
            assert len(plotted(page, "cpu-chart").values) == 2
            QTest.mouseClick(following, Qt.MouseButton.LeftButton)
            wait_for(lambda: page.table.data.view.sample.seq == 2)
            move(1)
            wait_for(lambda: page.table.data.view.sample.seq == 1)
            assert (
                page.table.data.view.offset and page.table.data.rows[-1].birth == 11001
            )
            move(0)
            wait_for(lambda: page.table.data.view.sample.seq == 2)
            assert not page.table.data.view.offset

            def select_metric(panel: Page, key: str) -> None:
                selected = _state(panel.tab).metrics
                panel.click("metrics")
                pump()
                popup = QApplication.activePopupWidget()
                assert isinstance(popup, QMenu)
                action = next(a for a in popup.actions() if a.objectName() == key)
                assert action.isCheckable() and action.isChecked() == (key in selected)
                QTest.mouseClick(
                    popup,
                    Qt.MouseButton.LeftButton,
                    pos=popup.actionGeometry(action).center(),
                )
                assert popup.isVisible()
                popup.close()
                wait_for(
                    lambda: (
                        (key in dict(plotted(panel, "detail-plot").lines))
                        != (key in selected)
                    )
                )

            cpu = page.control("cpu-chart")
            QTest.mouseClick(cpu, Qt.MouseButton.LeftButton)
            graph = list(desk.sessions.values())[-1]
            assert graph.title == "System CPU"
            detail = Page(graph)
            wait_for(lambda: detail.has("detail-plot"))
            assert tuple(dict(plotted(detail, "detail-plot").lines)) == ("cpu",)
            assert len(detail.control("metrics").actions()) == 8
            menu = detail.control("menu")
            assert [menu.itemText(i) for i in range(menu.count())] == [
                "1 minute",
                "10 minutes",
                "1 hour",
                "All",
            ]
            assert menu.currentIndex() == 0
            QTest.keyClick(menu, Qt.Key.Key_Down)
            wait_for(lambda: _state(graph).window == 600 and menu.currentIndex() == 1)
            wait_for(lambda: len(plotted(detail, "detail-plot").times) == 3)
            draw = detail.control("detail-plot")
            tabs = len(desk.sessions)
            select_metric(detail, "rss")
            assert tuple(dict(plotted(detail, "detail-plot").lines)) == ("cpu", "rss")
            assert menu.currentIndex() == 1
            hit = draw.hover_filter.area.areas[0][0]
            point = QPoint(round(hit.left), round((hit.top + hit.bottom) / 2))
            QTest.mouseMove(draw, point)
            pump()
            assert "13%" in draw.hover_filter.tip.text()
            QTest.mouseClick(draw, Qt.MouseButton.LeftButton, pos=point)
            wait_for(lambda: page.table.data.view.sample.seq == 0)
            assert len(desk.sessions) == tabs and history(page).value() == -2
            assert not desk.errors
            desk.close(graph.id)
            wait_for(lambda: len(desk.sessions) == 1)
            page.click("mem-chart")
            memory = Page(list(desk.sessions.values())[-1])
            wait_for(lambda: memory.has("detail-plot"))
            assert tuple(dict(plotted(memory, "detail-plot").lines)) == ("rss",)
            assert memory.control("menu").currentIndex() == 0
            assert len(memory.control("metrics").actions()) == 8
            select_metric(memory, "cpu")
            assert tuple(dict(plotted(memory, "detail-plot").lines)) == ("rss", "cpu")
            desk.close(memory.tab.id)
            wait_for(lambda: len(desk.sessions) == 1)
            launch("CPU Cores")
            cores = Page(list(desk.sessions.values())[-1])
            assert cores.tab.title == "CPU Cores"
            wait_for(
                lambda: (
                    cores.has("detail-plot")
                    and bool(plotted(cores, "detail-plot").cores)
                    and all(plotted(cores, "detail-plot").cores)
                )
            )
            assert not cores.has("metrics")
            grid = cores.control("detail-plot")
            # A shell update must keep the chart and its current data.
            frame = grid.series
            desk.changed()
            pump()
            assert cores.control("detail-plot") is grid and grid.series is frame
            area = grid.hover_filter.area
            assert len(area.tiles) == 12
            tile = area.tiles[1]
            x, y = round(tile.right), round((tile.top + tile.bottom) / 2)
            assert area.hover(x, y).startswith("CPU 1  ·  3%")
            QTest.mouseClick(grid, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
            wait_for(lambda: page.table.data.view.sample.seq == 2)
            assert len(desk.sessions) == 2 and not desk.errors

            # An inspector opened from a second list must return to that list.
            desk.close(cores.tab.id)
            launch("Process List")
            wait_for(lambda: len(pages()) == 2 and all(p.table.data for p in pages()))
            origin = next(p for p in pages() if p.tab is not page.tab)

            # Move a list out of its launch pane into a new third column.
            launch("Process List")
            moved = Page(list(desk.sessions.values())[-1])
            assert moved.tab.tool_id == LIST
            desk.workbench.split(moved.tab.id, region="compare", edge="right")
            wait_for(lambda: len(pages()) == 3 and all(p.table.data for p in pages()))
            regions = desk.workbench.presentation.regions
            assert len(regions) == 3
            assert {r.selected for r in regions} == {p.tab.id for p in pages()}
            target = next(r.id for r in regions if r.selected == moved.tab.id)
            cell = moved.table.visualRect(moved.table.model().index(0, 0))
            QTest.mouseClick(
                moved.table.viewport(), Qt.MouseButton.LeftButton, pos=cell.center()
            )
            detail = list(desk.sessions.values())[-1]
            assert detail.params["origin"] == moved.tab.id
            assert {r.id: r.selected for r in desk.workbench.presentation.regions} == {
                r.id: detail.id if r.id == target else r.selected for r in regions
            }
            desk.close(detail.id)
            desk.close(moved.tab.id)
            wait_for(lambda: len(pages()) == 2 and all(p.table.data for p in pages()))

            index = next(
                i for i, row in enumerate(origin.table.data.rows) if row.pid == 1000
            )
            origin.table.open_row(index)
            inspector = list(desk.sessions.values())[-1]
            assert inspector.params["origin"] == origin.tab.id

            def click_usage(key: str, seq: int) -> None:
                desk.workbench.select(inspector.id)
                panel = Page(inspector)
                wait_for(lambda: panel.has(key) and len(plotted(panel, key).times) == 3)
                widget = panel.control(key)
                area = widget.hover_filter.area
                times = area.series.times
                fraction = (times[seq] - times[0]) / (times[-1] - times[0])
                x = round(area.left + (area.right - area.left) * fraction)
                y = round((area.top + area.bottom) / 2)
                QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
                wait_for(lambda: origin.table.data.view.sample.seq == seq)
                assert history(origin).value() == seq - 2
                assert page.table.data.view.sample.seq == 2
                assert len(desk.sessions) == 3 and not desk.errors

            click_usage("process-cpu", 0)
            click_usage("process-rss", 1)
            desk.workbench.select(inspector.id)
            info = Page(inspector)
            wait_for(lambda: info.has("open-metrics"))
            preview_range = info.control("menu")
            assert [
                preview_range.itemText(i) for i in range(preview_range.count())
            ] == [
                "1 minute",
                "10 minutes",
                "1 hour",
                "All",
            ]
            assert preview_range.currentIndex() == 0
            QTest.keyClick(preview_range, Qt.Key.Key_Down)
            wait_for(lambda: _state(info.tab).window == 600)
            info.click("open-metrics")
            chart = Page(list(desk.sessions.values())[-1])
            wait_for(
                lambda: (
                    chart.has("metrics")
                    and len(plotted(chart, "detail-plot").times) == 3
                )
            )
            detail_range = chart.control("menu")
            assert detail_range.currentIndex() == 1
            QTest.keyClick(detail_range, Qt.Key.Key_End)
            wait_for(lambda: _state(chart.tab).window == 0)
            assert _state(info.tab).window == 600

            for key in ("disk_read_bytes", "disk_written_bytes"):
                select_metric(chart, key)
            lines = dict(plotted(chart, "detail-plot").lines)
            assert lines["disk_read_bytes"].values == (None, 1024, 1024)
            assert lines["disk_written_bytes"].values == (None, 2048, 2048)
            widget = chart.control("detail-plot")
            area = widget.hover_filter.area
            assert len(area.areas) == 3
            hit = area.areas[0][0]
            assert area.target(hit.left, hit.top) == lines["cpu"].targets[0]
            assert "Disk read" in area.hover(hit.right, hit.top)
            QTest.mouseClick(
                widget,
                Qt.MouseButton.LeftButton,
                pos=QPoint(round(hit.left), round(hit.top)),
            )
            wait_for(lambda: origin.table.data.view.sample.seq == 0)
            desk.close(chart.tab.id)
            launch("Graph")
            system = Page(list(desk.sessions.values())[-1])
            wait_for(
                lambda: (
                    system.has("metrics")
                    and system.has("menu")
                    and system.has("detail-plot")
                )
            )
            assert len(plotted(system, "detail-plot").lines) == 2
            assert not system.has("line-cpu")
            select_metric(system, "rss")
            wait_for(lambda: len(plotted(system, "detail-plot").lines) == 1)
            # Pyrolyze owns the checks and prevents unchecking the last line.
            actions = {
                action.objectName(): action
                for action in system.control("metrics").actions()
            }
            assert len(actions) == 8
            assert actions["cpu"].isChecked() and not actions["cpu"].isEnabled()
            assert not actions["rss"].isChecked() and actions["rss"].isEnabled()
            select_metric(system, "network_bytes_sent")
            select_metric(system, "disk_read_bytes")
            wait_for(lambda: not plotted(system, "detail-plot").progress)
            machine = dict(plotted(system, "detail-plot").lines)
            assert machine["disk_read_bytes"].values == (None, 5000, 5000)
            assert machine["network_bytes_sent"].values == (None, 100, 100)

            # A live tick during a drag must preserve both the thumb and its
            # reference sample. On release the distance catches up to live.
            slider = history(system)
            state = _state(system.tab)
            wait_for(lambda: slider.minimum() == -2 and slider.value() == 0)
            track_width = slider.width()
            option = QStyleOptionSlider()
            slider.initStyleOption(option)
            handle = slider.style().subControlRect(
                QStyle.ComplexControl.CC_Slider,
                option,
                QStyle.SubControl.SC_SliderHandle,
                slider,
            )
            QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=handle.center())
            wait_for(slider.isSliderDown)
            QTest.mouseMove(slider, slider.rect().center())
            wait_for(
                lambda: (
                    state.history
                    and state.history.sample
                    and state.history.sample.seq == 1
                )
            )
            fourth = sample(3, 951)
            fourth.rows[1001] = third.rows[1001]
            writer.append(difference(third, fourth), "boot")
            wait_for(
                lambda: (
                    isinstance(state.latest, View)
                    and state.latest.sample
                    and state.latest.sample.seq == 3
                )
            )
            pump()
            assert history(system) is slider and slider.width() == track_width
            assert (slider.minimum(), slider.value()) == (-2, -1), (
                slider.minimum(),
                slider.value(),
            )
            QTest.mouseRelease(
                slider, Qt.MouseButton.LeftButton, pos=slider.rect().center()
            )
            wait_for(lambda: slider.minimum() == -3 and slider.value() == -2)
            assert (
                state.history and state.history.sample and state.history.sample.seq == 1
            )
            QTest.keyClick(slider, Qt.Key.Key_End)
            wait_for(lambda: slider.value() == 0 and state.history is None)
            assert not desk.errors


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
