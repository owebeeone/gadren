"""Exercise both real dialogs with synthetic processes and a harmless controller."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_confirmation(tmp_path: Path) -> None:
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        timeout=25,
        check=True,
    )


def exercise(root: Path) -> None:
    from gadren import panel_state as panels
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.store import Machine, Recorder, View

    calls = []
    panels.act = lambda view, pid, birth, **kw: calls.append((pid, birth, kw))
    row = Row(40001, 999, "Synthetic worker", cpu=133, rss=3 * 2**20)
    sample = Snapshot("test", 0, 1, 0, 1024, 512, {row.pid: row})
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    def respond() -> None:
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            observed.append((box.text(), box.defaultButton().text()))
            if response == "close":
                box.close()
            else:
                next(b for b in box.buttons() if b.text() == response).click()

    with Recorder(root, Machine(metrics_only=True, interval_ms=10000)) as rec:
        rec.append(difference(None, sample), "fixture")
        with mounted(root, rec.name) as (desk, native, _):
            desk.open(panels.inspect_link(row, View(Machine(), "recording", sample)))
            desk.host.module.run(native, desk.host, 0.9)
            page = next(
                v
                for v in desk.host.views.values()
                if "force" in getattr(v, "items", {})
            )
            tab = page.mount.tab
            assert tab.title == row.name and tab.tool.label == "Process Inspector"
            for key, tooltip in (("process-cpu", "133%"), ("process-rss", "3.0 MiB")):
                widget = page.controls[key]
                area = widget.hover_filter.area
                assert area.hover(area.right, area.top).startswith(tooltip + "  ·  ")
            assert not desk.errors
            buttons = {key: page.controls[key] for key in ("grace", "force")}
            for key, label in (("grace", "Request exit"), ("force", "Force terminate")):
                if key == "grace" and sys.platform == "win32":
                    assert not page.items[key].enabled
                    continue
                for response in ("Cancel", "close", label):
                    before = len(calls)
                    observed: list[tuple[str, str]] = []
                    QTimer.singleShot(75, respond)
                    buttons[key].click()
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
    exercise(Path(sys.argv[1]))
