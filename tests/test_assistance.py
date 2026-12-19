"""Installed plugin, real Qt controls and standard MCP stdio messages."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import pytest

HOST = Path(__file__).resolve().parents[1] / "tools" / "assistance_host.py"


def test_registered_factory() -> None:
    pytest.importorskip("gryth_pyrolyze")
    from gryth_pyrolyze import Desktop

    (factory,) = entry_points(group="gryth.plugins", name="assistance")
    desktop = Desktop(backend="qt6")
    try:
        desktop.add(factory.load())
        assert not desktop.errors
    finally:
        asyncio.run(desktop.shutdown())


@pytest.mark.skipif(
    not all(
        os.environ.get(key) for key in ("GLADE_NODE", "WIRE", "BRIDGE", "ASSISTANCE")
    ),
    reason="requires Glade and bridge fixtures",
)
def test_live_assistance(tmp_path: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    root = tmp_path / "private"
    with subprocess.Popen(
        [sys.executable, HOST, "host", root, "--port", str(port)],
        stdout=(tmp_path / "node.log").open("w"),
    ) as node:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                assert node.poll() is None
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                pytest.fail("Glade node not ready")
            subprocess.run(
                [sys.executable, __file__, str(root)],
                check=True,
                timeout=100,
                env={
                    **os.environ,
                    "QT_QPA_PLATFORM": "offscreen",
                    "GADREN_ASSISTANCE_CONFIG": str(root / "host" / "config.json"),
                },
            )
        finally:
            node.terminate()


def exercise(root: Path) -> None:
    from PySide6.QtWidgets import QApplication
    from qt_page import Page

    from gadren.assistance import TOOL
    from gadren.desktop import mounted
    from gadren.feed import Monitor
    from gadren.store import Machine, View

    (factory,) = entry_points(group="gryth.plugins", name="assistance")
    monitor = Monitor(root / "recordings", Machine(interval_ms=1000, metrics_only=True))
    name = monitor.start()
    bridge = subprocess.Popen(
        [sys.executable, HOST, "bridge", root], stdin=-1, stdout=-1, text=True
    )

    def call(method: str, **kwargs: object) -> dict[str, Any]:
        assert bridge.stdin and bridge.stdout
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": method, "arguments": kwargs},
        }
        bridge.stdin.write(json.dumps(request) + "\n")
        bridge.stdin.flush()
        return json.loads(bridge.stdout.readline())["result"]["structuredContent"]

    try:
        with mounted(root / "recordings", name, [factory.load()]) as (
            desk,
            native,
            source,
        ):

            def wait(condition: Callable[[], bool]) -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    desk.host.tick()
                    QApplication.processEvents()
                    assert not desk.errors, desk.errors
                    if condition():
                        return
                    time.sleep(0.02)
                raise AssertionError((panel.status, desk.errors))

            desk.host.module.run(native, desk.host, 0.5)
            (process_list,) = desk.sessions.values()
            (menu,) = [item for item in desk.host.menu() if item.id == TOOL]
            menu.action()
            (tab,) = [t for t in desk.sessions.values() if t.tool_id == TOOL]
            page = Page(tab)
            panel = tab.read(tab.keys.key(TOOL))
            wait(
                lambda: (
                    page.has("assist-connect")
                    and isinstance(source.latest, View)
                    and source.latest.live()
                )
            )
            assert not call("listSessions")["sessions"]
            assert "desktop startup recording" in page.control("assist-fields").text()
            desk.close(process_list.id)
            wait(lambda: process_list.retired and len(source.callbacks) == 1)
            # A missing host is recoverable without restarting the desktop.
            page.type_text("assist-path", str(root / "missing.json"))
            wait(lambda: isinstance(source.latest, View) and source.latest.live())
            page.click("assist-connect")
            wait(
                lambda: (
                    panel.status.startswith("Check the config")
                    and page.has("assist-connect")
                )
            )
            page.type_text("assist-path", os.environ["GADREN_ASSISTANCE_CONFIG"])
            assert not call("listSessions")["sessions"]
            wait(lambda: isinstance(source.latest, View) and source.latest.live())
            page.click("assist-connect")
            wait(
                lambda: page.has("assist-stop") and panel.status.startswith("Connected")
            )
            (ad,) = call("listSessions")["sessions"]

            assert ad["label"] == page.control("assist-label").text().removeprefix(
                "Session: "
            )
            assert not page.control("assist-path").isEnabled()
            assert not page.control("assist-cpu").isEnabled()

            def request() -> str:
                token = call("requestPairing", sessionKey=ad["sessionKey"])["token"]
                wait(lambda: page.has("assist-approve"))
                assert call("readState", token=token)["status"] != "observed"
                return token

            refused = request()
            page.click("assist-decline")
            wait(
                lambda: (
                    not page.has("assist-decline")
                    and panel.status.startswith("Connected")
                )
            )
            assert call("pairingStatus", token=refused)["status"] == "refused"
            token = request()
            page.click("assist-approve")
            wait(lambda: panel.status.startswith("Approved"))
            assert call("pairingStatus", token=token)["status"] == "accepted"

            def read() -> dict[str, Any]:
                response = call("readState", token=token)
                assert response["status"] == "observed", (
                    response,
                    panel.status,
                    isinstance(source.latest, View) and source.latest.live(),
                )
                return response["payload"]["state"]

            assert ad["capabilities"]["actions"] == {}
            first = read()
            assert set(first) == {"sampleSequence"}
            wait(lambda: read()["sampleSequence"] > first["sampleSequence"])
            page.click("assist-stop")
            wait(lambda: page.has("assist-connect"))
            assert call("readState", token=token)["status"] != "observed"
            page.click("assist-cpu")
            wait(lambda: page.control("assist-cpu").text() == "Exclude system CPU")
            wait(lambda: isinstance(source.latest, View) and source.latest.live())
            page.click("assist-connect")
            wait(lambda: panel.status.startswith("Connected"))
            old = ad
            (ad,) = [a for a in call("listSessions")["sessions"] if a != old]
            token = request()
            page.click("assist-approve")
            wait(lambda: panel.status.startswith("Approved"))
            assert call("pairingStatus", token=token)["status"] == "accepted"
            assert set(read()) == {"sampleSequence", "systemCpuPercent"}
            # Simulate an origin switch on the live feed. Its first value must
            # revoke the grant before any scalar from the new epoch is sent.
            from msgspec.structs import replace

            current = source.latest
            assert isinstance(current, View) and current.sample
            epoch = current.sample.epoch
            source._post(
                replace(current, sample=replace(current.sample, epoch="other"))
            )
            wait(lambda: page.has("assist-connect"))
            assert call("readState", token=token)["status"] != "observed"
            wait(
                lambda: (
                    isinstance(source.latest, View)
                    and source.latest.sample is not None
                    and source.latest.sample.epoch == epoch
                )
            )
            wait(lambda: isinstance(source.latest, View) and source.latest.live())
            page.click("assist-connect")
            wait(lambda: panel.status.startswith("Connected"))
            worker = panel.connection.thread
            desk.close(tab.id)
            wait(lambda: not worker.is_alive() and not source.callbacks)
            assert source.latest is None
            menu.action()
            (tab,) = [
                t for t in desk.sessions.values() if t.tool_id == TOOL and not t.retired
            ]
            page = Page(tab)
            panel = tab.read(tab.keys.key(TOOL))
            wait(lambda: page.has("assist-connect"))
            previous = {a["sessionKey"] for a in call("listSessions")["sessions"]}
            wait(lambda: isinstance(source.latest, View) and source.latest.live())
            page.click("assist-connect")
            wait(lambda: panel.status.startswith("Connected"))
            (ad,) = [
                a
                for a in call("listSessions")["sessions"]
                if a["sessionKey"] not in previous
            ]
            token = request()
            page.click("assist-approve")
            wait(lambda: panel.status.startswith("Approved"))
            assert call("pairingStatus", token=token)["status"] == "accepted"
            worker = panel.connection.thread
        assert not worker.is_alive()
        assert call("readState", token=token)["status"] != "observed"
    finally:
        assert bridge.stdin
        bridge.stdin.close()
        bridge.wait(timeout=5)
        monitor.close()


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
