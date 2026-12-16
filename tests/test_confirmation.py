"""Exercise both real dialogs with synthetic processes and a harmless controller."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("backend", ["qt6", "tk"])
def test_confirmation(backend, tmp_path):
    if (
        backend == "tk"
        and sys.platform.startswith("linux")
        and not os.getenv("DISPLAY")
    ):
        pytest.skip("Tk requires a display")
    subprocess.run(
        [sys.executable, __file__, backend, str(tmp_path)],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        timeout=25,
        check=True,
    )


def exercise(backend, root):
    from gadren import panel_state as panels
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder, View

    calls = []
    panels.act = lambda view, pid, birth, **kw: calls.append((pid, birth, kw))
    row = Row(40001, 999, "Synthetic worker", cpu=133, rss=3 * 2**20)
    sample = Snapshot("test", 0, 1, 0, 1024, 512, {row.pid: row})
    if backend == "qt6":
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox

        def respond():
            box = QApplication.activeModalWidget()
            if isinstance(box, QMessageBox):
                observed.append((box.text(), box.defaultButton().text()))
                if response == "close":
                    box.close()
                else:
                    next(b for b in box.buttons() if b.text() == response).click()
    else:
        import tkinter as tk
        from tkinter import simpledialog, ttk

        original = tk.Tk.loadtk

        def invisible(self, *args, **kwargs):
            original(self, *args, **kwargs)
            self.attributes("-alpha", 0.0)

        tk.Tk.loadtk = invisible

        def respond():
            box = next(
                c
                for c in page.window().winfo_children()
                if isinstance(c, simpledialog.Dialog)
            )
            widgets = [
                w for frame in box.winfo_children() for w in frame.winfo_children()
            ]
            question = next(w for w in widgets if isinstance(w, ttk.Label))
            buttons = [w for w in widgets if isinstance(w, ttk.Button)]
            default = next(b for b in buttons if str(b["default"]) == "active")
            observed.append((question["text"], default["text"]))
            if response == "close":
                box.cancel()
            else:
                next(b for b in buttons if b["text"] == response).invoke()

    with Recorder(root, Machine(metrics_only=True, interval_ms=10000)) as rec:
        rec.append(difference(None, sample), "fixture")
        with mounted(root, rec.name, backend) as (desk, native, _):
            desk.open(panels.inspect_link(row, View(Machine(), "recording", sample)))
            desk.host.module.run(native, desk.host, 0.9)
            page = next(
                v
                for v in desk.host.views.values()
                if "force" in getattr(v, "items", {})
            )
            tab = page.mount.tab
            assert tab.title == row.name and tab.tool.label == "Process Inspector"
            for key, expected in (("process-cpu", "133%"), ("process-rss", "3.0 MiB")):
                widget = page.controls[key]
                area = (
                    widget.hover_filter.area if backend == "qt6" else widget.plot_area
                )
                assert area.hover(area.right, area.top).startswith(expected + "  ·  ")
            assert not desk.errors
            buttons = {key: page.controls[key] for key in ("grace", "force")}
            for key, label in (("grace", "Request exit"), ("force", "Force terminate")):
                if key == "grace" and sys.platform == "win32":
                    assert not page.items[key].enabled
                    continue
                for response in ("Cancel", "close", label):
                    before = len(calls)
                    observed = []
                    if backend == "qt6":
                        QTimer.singleShot(75, respond)
                        buttons[key].click()
                    else:
                        page.window().after(75, respond)
                        buttons[key].invoke()
                    assert len(observed) == 1, (desk.errors, panels._state(tab).notice)
                    question, default = observed[0]
                    assert row.name in question and str(row.pid) in question
                    assert default == "Cancel"
                    desk.host.tick()
                    assert all(page.controls[k] is b for k, b in buttons.items())
                    assert not {"cancel", "force-now"}.intersection(page.items)
                    expected = [
                        (
                            row.pid,
                            row.birth,
                            {"force": key == "force", "confirmed": True},
                        )
                    ]
                    assert calls[before:] == (expected if response == label else [])
            assert not desk.errors, desk.errors


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
