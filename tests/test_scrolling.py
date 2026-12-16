"""Exercise native scrolling with synthetic identities and a real Gyldan watch."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.mark.parametrize("backend", ["qt6", "tk"])
def test_continuous_scroll(tmp_path, backend):
    if (
        backend == "tk"
        and sys.platform.startswith("linux")
        and not os.environ.get("DISPLAY")
    ):
        pytest.skip("Tk requires a display")
    subprocess.run(
        [sys.executable, __file__, backend, str(tmp_path)],
        check=True,
        timeout=30,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
    )


def exercise(backend, root):
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder

    if backend == "tk":
        import tkinter as tk

        load = tk.Tk.loadtk

        def invisible(self, *args, **kwargs):
            load(self, *args, **kwargs)
            self.attributes("-alpha", 0.0)

        tk.Tk.loadtk = invisible
    else:
        from PySide6.QtCore import QPoint, Qt, QTimer
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication

    def sample(seq, count):
        rows = {
            i: Row(
                i,
                i + 10000,
                ("First" if i % 2 else "Second") + str(i),
                (2000 - i) / 10 if i < 1945 else None,
                i * 1024 + seq,
            )
            for i in range(1000, 1000 + count)
        }
        return Snapshot("epoch", seq, seq + 1, 13, 100, 45, rows)

    with Recorder(root, Machine(metrics_only=True)) as writer:
        first = sample(0, 945)
        writer.append(difference(None, first), "boot")
        with mounted(root, writer.name, backend) as (desk, native, _):
            desk.host.module.run(native, desk.host, 1.0)
            page = next(v for v in desk.host.views.values() if v.kind == "page")
            table = page.table

            def pump():
                desk.host.tick()
                if backend == "tk":
                    native.host.root.update()
                else:
                    QApplication.processEvents()

            def position():
                if backend == "tk":
                    return table.canvas.canvasy(0)
                return table.verticalScrollBar().value()

            def wait_for(condition):
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    pump()
                    if condition():
                        return
                    time.sleep(0.02)
                raise AssertionError("provider did not deliver the expected update")

            def launch(label):
                if backend == "tk":
                    next(i for i in desk.host.menu() if i.label == label).action()
                else:

                    def choose():
                        popup = QApplication.activePopupWidget()
                        action = next(
                            (a for a in popup.actions() if a.text() == label), None
                        )
                        if action:
                            QTest.mouseClick(
                                popup,
                                Qt.LeftButton,
                                Qt.NoModifier,
                                popup.actionGeometry(action).center(),
                            )
                        else:
                            popup.close()

                    QTimer.singleShot(75, choose)
                    desk.host.popup()

            if backend == "qt6":
                table.window().show()
                pump()

            def pages():
                return [
                    v
                    for v in desk.host.views.values()
                    if v.kind == "page" and "sort-name" in v.items
                ]

            def check_bar(page):
                table = page.table
                if backend == "qt6":
                    bar = table.verticalScrollBar()
                    style = bar.styleSheet()
                    assert bar.width() == 10 and "border-radius:4px" in style
                    assert page.t.border in style and page.t.faint in style
                    assert (
                        table.model().index(0, 0).data(Qt.TextAlignmentRole)
                        & Qt.AlignRight
                    )
                else:
                    assert table.bar.winfo_width() == 10
                    assert page.t.border[1:] in str(table.bar.cget("style"))
                    assert table.bar.identify(5, 6).endswith("thumb")
                    pid = next(
                        c
                        for c in table.canvas.find_withtag("cells")
                        if table.canvas.type(c) == "text"
                    )
                    assert table.canvas.itemcget(pid, "anchor") == "e"

            check_bar(page)
            if backend == "tk":
                bar = page.table.bar
                bar.event_generate("<ButtonPress-1>", x=5, y=6)
                bar.event_generate("<B1-Motion>", x=5, y=60)
                bar.event_generate("<ButtonRelease-1>", x=5, y=60)
                wait_for(lambda: position() > 0)
                table.canvas.yview_moveto(0)
                pump()
            launch("Process List")
            assert len(desk.workbench.presentation.regions) == 2
            wait_for(
                lambda: (
                    len(pages()) == 2
                    and all(v.width() > 420 and v.width() < 680 for v in pages())
                )
            )
            launch("Settings")
            wait_for(lambda: any("dark" in v.items for v in desk.host.views.values()))
            settings = next(v for v in desk.host.views.values() if "dark" in v.items)
            settings.invoke("dark")
            wait_for(
                lambda: len(pages()) == 2 and all(v.a.theme == "dark" for v in pages())
            )

            def table_size():
                visible = next(
                    v
                    for v in pages()
                    if v.table.data is not None
                    and (
                        v.table.isVisible()
                        if backend == "qt6"
                        else v.table.canvas.winfo_ismapped()
                    )
                )
                if backend == "qt6":
                    return visible.table.font().pixelSize(), visible.table.rowHeight(0)
                return -visible.table.font.cget("size"), visible.table.step

            initial = table_size()
            change = settings.mount.tab.read(desk.keys.SET_APPEARANCE)
            change(font_scale=11)
            wait_for(lambda: table_size()[0] > initial[0])
            change(zoom=1.2)
            wait_for(lambda: table_size()[1] > initial[1])
            change(zoom=1.5, font_scale=15)
            wait_for(lambda: all(v.a.zoom == 1.5 for v in pages()))
            assert initial[0] <= table_size()[0] < 29
            change(zoom=1.0, font_scale=10)
            wait_for(lambda: table_size() == initial)
            desk.close(settings.mount.tab.id)
            wait_for(
                lambda: len(pages()) == 2 and all(v.table is not None for v in pages())
            )
            page, peer = sorted(pages(), key=lambda v: v.mount.tab.id)
            if backend == "qt6":
                page.table.window().resize(910, 660)
                wait_for(lambda: all(410 < v.width() < 460 for v in pages()))
                pump()
                for v in pages():
                    t = v.table
                    assert t.isVisible()
                    assert (
                        t.columnViewportPosition(3) + t.columnWidth(3)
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
            else:
                assert all(v.table.canvas.winfo_ismapped() for v in pages())
            for v in pages():
                assert [k for k in v.items if k.startswith("sort-")] == [
                    "sort-pid",
                    "sort-name",
                    "sort-cpu",
                    "sort-rss",
                ]
                assert v.table.data.text(0, 0) == "1000"
                assert v.table.data.text(0, 1) == "Second1000"
            check_bar(page)
            narrow = [box[2] for box in page._columns]
            for key, pid in (
                ("rss", 1944),
                ("name", 1001),
                ("pid", 1000),
                ("cpu", 1000),
            ):
                page.invoke("sort-" + key)
                wait_for(lambda key=key: page.table.data.order[1] == key)
                assert page.table.data.rows[0].pid == pid
                assert peer.table.data.order[1] == "cpu"
            table = page.table
            assert len(table.data.rows) == 945 and len(page.controls) < 30
            if backend == "tk":
                canvas = table.canvas
                assert canvas.winfo_height() > 60
                canvas.event_generate("<MouseWheel>", delta=-120)
            else:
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
                    Qt.NoButton,
                    Qt.NoModifier,
                    Qt.ScrollUpdate,
                    False,
                )
                QApplication.sendEvent(table.viewport(), wheel)
            wait_for(lambda: position() > 0)
            if backend == "tk":
                canvas.yview_moveto(0.42)
            else:
                bar.setValue(bar.maximum() // 2)
            pump()
            offset = position()
            second = sample(1, 951)
            writer.append(difference(first, second), "boot")
            wait_for(lambda: table.data.view.sample.seq == 1)
            assert len(table.data.rows) == 951 and position() == offset
            if backend == "tk":
                canvas.yview_moveto(1)
                wait_for(lambda: canvas.yview()[1] > 0.999)
                assert (
                    position() <= 950 * table.step < position() + canvas.winfo_height()
                )
            else:
                bar.setValue(bar.maximum())
                pump()
                assert table.rowAt(table.viewport().height() - 1) == 950
            page.invoke("filter", "First")
            wait_for(lambda: len(table.data.rows) == 475)
            assert position() == 0
            assert len(peer.table.data.rows) == 951 and peer.table.data.order[0] == ""
            if backend == "qt6":
                assert peer.table.verticalScrollBar().value() == 0
            else:
                assert peer.table.canvas.canvasy(0) == 0
            desk.close(peer.mount.tab.id)
            wait_for(
                lambda: (
                    len(desk.workbench.presentation.regions) == 1
                    and pages()[0].width() > 850
                )
            )
            page = pages()[0]
            table = page.table
            wait_for(lambda: page._columns[1][2] > narrow[1] + 200)
            wide = [box[2] for box in page._columns]
            assert wide[0] == narrow[0] and wide[2:] == narrow[2:], (wide, narrow)
            assert wide[1] > narrow[1] + 200
            if backend == "qt6":
                bar = table.verticalScrollBar()
            else:
                canvas = table.canvas
            page.invoke("sort-pid")
            page.invoke("sort-pid")
            wait_for(lambda: table.data.rows[0].pid == 1949)
            if backend == "tk":
                canvas.winfo_toplevel().geometry("780x530")
            else:
                table.window().resize(780, 530)
            wait_for(lambda: page.width() < 820)
            pump()
            if backend == "tk":
                canvas.yview_moveto(1)
                wait_for(lambda: canvas.yview()[1] > 0.999)
                assert len(canvas.find_withtag("cells")) < 200
                y = round(474.5 * table.step - position())
                assert 0 <= y < canvas.winfo_height()
                canvas.event_generate("<ButtonPress-1>", x=20, y=y)
            else:
                bar.setSliderPosition(bar.maximum())
                pump()
                last = table.model().index(474, 0)
                box = table.visualRect(last)
                assert box.intersects(table.viewport().rect())
                assert table.indexAt(box.center()) == last
                QTest.mousePress(
                    table.viewport(), Qt.LeftButton, Qt.NoModifier, box.center()
                )
            # Reuse the PID during a click. The replacement must not be selected.
            third = sample(2, 951)
            third.rows[1001] = Row(1001, 90000, "First replacement")
            writer.append(difference(second, third), "boot")
            wait_for(lambda: table.data.view.sample.seq == 2)
            assert table.data.rows[-1].birth == 90000
            if backend == "tk":
                canvas.event_generate("<ButtonRelease-1>", x=20, y=y)
            else:
                QTest.mouseRelease(
                    table.viewport(), Qt.LeftButton, Qt.NoModifier, box.center()
                )
            wait_for(lambda: len(desk.sessions) == 2)
            tab = list(desk.sessions.values())[-1]
            assert tab.params["pid"] == 1001 and tab.params["birth"] == 11001
            assert not desk.errors


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
