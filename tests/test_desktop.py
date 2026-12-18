"""Run the Qt event loop in separate interpreters with metrics only."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch


def test_provider(tmp_path: Path) -> None:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        env=env,
        timeout=30,
        check=True,
    )


def exercise(root: Path) -> None:
    from qt_page import Page

    from gadren.configuration import CONFIGURATION
    from gadren.desktop import LIST, ToolLink, mounted
    from gadren.feed import Monitor
    from gadren.panels import ProcessRows, _state, inspector_form, process_form
    from gadren.store import Machine, View

    monitor = Monitor(root, Machine(interval_ms=500, metrics_only=True))
    try:
        name = monitor.start()
        with mounted(root, name) as (desk, native, source):
            assert [tab.tool_id for tab in desk.sessions.values()] == [LIST]
            menu = desk.host.menu()
            settings = [item for item in menu if item.id == "gryth.settings"]
            assert (
                len(settings) == 1
                and settings[0].enabled
                and settings[0].label == "Settings"
            )
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QApplication, QWidget

            from gadren.actions import page_widget
            from gadren.qt_table import ProcessTable

            desk.host.module.run(native, desk.host, 0.8)
            # On a Pi the first inventory can overlap Qt startup and a
            # reconnect. Wait for a delta, not a fixed number of seconds.
            deadline = time.monotonic() + 10
            while True:
                desk.host.tick()
                QApplication.processEvents()
                assert not desk.errors, desk.errors
                latest = source.latest
                if isinstance(latest, View) and latest.sample and latest.sample.seq > 0:
                    break
                if time.monotonic() >= deadline:
                    raise AssertionError(
                        f"No second sample. Monitor error {monitor.error}"
                    )
                time.sleep(0.02)
            page = page_widget(next(iter(desk.sessions.values())))
            assert page is not None, desk.errors
            assert all(
                not page.findChild(QWidget, name)
                for name in ("pages", "backpage", "more")
            )
            table = page.findChild(ProcessTable)
            assert table is not None and table.data and table.data.view.sample
            assert len(table.data.rows) == len(table.data.view.sample.rows) > 11
            for i, key in enumerate(("pid", "name", "cpu", "rss")):
                assert table.data.fields[i] == key
                role = Qt.ItemDataRole.TextAlignmentRole
                flag = (
                    Qt.AlignmentFlag.AlignLeft
                    if key == "name"
                    else Qt.AlignmentFlag.AlignRight
                )
                assert (
                    table.model().headerData(i, Qt.Orientation.Horizontal, role) & flag
                )
            table.open_row(0)
            assert len(desk.sessions) == 2 and not desk.errors, desk.errors
            first, second = desk.sessions.values()
            assert second.params["pid"] >= 0
            desk.open(ToolLink(LIST))
            third = list(desk.sessions.values())[-1]
            _state(first).choose("rss")
            _state(first).search("an impossible filter")
            assert _state(third).query == "" and _state(third).sort == "cpu"
            desk.delivery.drain()
            assert any(item.id == "process" for item in inspector_form(second))
            assert any(item.id == "unavailable" for item in inspector_form(second))
            data = next(
                item.value for item in process_form(third) if item.id == "results"
            )
            assert isinstance(data, ProcessRows)
            index = next(n for n in (0, 1) if data.rows[n].pid != second.params["pid"])
            desk.open(data.link(index))
            fourth = list(desk.sessions.values())[-1]
            assert len(desk.sessions) == 4
            assert fourth.params["pid"] != second.params["pid"]
            desk.delivery.drain()
            assert any(item.id == "process" for item in inspector_form(fourth))
            for tab in (second, third, fourth, first):
                desk.workbench.detach(tab.id)
                floating = desk.workbench.presentation.floating
                assert len(floating) == 1
                desk.workbench.dock(floating[0])
                assert not desk.workbench.presentation.floating
            config = next(entry for entry in menu if entry.id == CONFIGURATION)
            assert config.label == "Configuration"
            config.action()
            desk.host.module.run(native, desk.host, 0.3)
            config_page = Page(
                next(t for t in desk.sessions.values() if t.tool_id == CONFIGURATION)
            )
            path = config_page.control("catalog-path")
            assert path.text() == str(root.resolve())
            assert (
                path.textInteractionFlags()
                & Qt.TextInteractionFlag.TextSelectableByMouse
            )
            assert config_page.control("database-name").text() == "gadren"
            with patch("gadren.configuration.admin_program", return_value=None):
                config_page.click("open-admin")
                desk.host.module.run(native, desk.host, 0.2)
                assert "PATH" in config_page.control("admin-notice").text()
            with (
                patch(
                    "gadren.configuration.admin_program",
                    return_value="gyldan-admin-gryth",
                ),
                patch(
                    "gadren.configuration.QProcess.startDetached",
                    return_value=(True, 42),
                ) as start,
            ):
                config_page.click("open-admin")
                start.assert_called_once_with(
                    "gyldan-admin-gryth", [str(root.resolve())]
                )
                desk.host.module.run(native, desk.host, 0.2)
                assert not config_page.has("admin-notice")
            settings[0].action()
            assert [tab.tool_id for tab in desk.sessions.values()].count(
                "gryth.settings"
            ) == 1
            assert not desk.errors, desk.errors
        assert monitor.thread.is_alive()
    finally:
        monitor.close()
    assert not monitor.thread.is_alive()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
