"""Use a local TAUT producer as SSH and independent Gyldan recordings."""

from __future__ import annotations

import os
import sys
import time
from pathlib import PurePosixPath
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import msgspec
import pytest

from gadren.launcher import LauncherPanel
from gadren.live import Live
from gadren.machines import BOOK, MachinePanel, Sources, save, saved
from gadren.recording_schema import MACHINE_FIELDS, Catalog, create_database
from gadren.store import Machine, Reader, Recorder, sessions

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from gryth_pyrolyze.binding import Binding
    from pyrolyze.desktop import PanelItem as Item
    from pytest import MonkeyPatch


def invoke(item: Item, *args: object) -> None:
    assert item.action is not None
    item.action(*args)


def test_saved_machines(tmp_path: Path) -> None:
    with Recorder(tmp_path, Machine(host="sample", age=3600)) as recorder:
        name = recorder.name
    sources = Sources(Live(tmp_path, name), False)
    panel = MachinePanel(sources)
    assert len(panel.recordings) == 1
    panel.edit(machine=panel.recordings[0][1])
    assert panel.editor is not None
    panel.edit_field("host", "-bad")
    panel.apply(panel.persist)
    assert panel.notice and not saved(tmp_path)
    panel.edit_field("host", "test@fixture.invalid")
    panel.edit_field("environment", "not-an-environment")
    panel.apply(panel.persist)
    assert panel.notice and not saved(tmp_path)
    panel.edit_field("environment", "a" * 32)
    panel.apply(panel.persist)
    assert not panel.notice
    [(key, original)] = saved(tmp_path).items()
    assert [info.name for info in Catalog(tmp_path).databases()] == ["gadren"]
    assert original.host == "test@fixture.invalid" and original.age == 3600
    assert original.environment == "a" * 32
    panel.edit(key, original)
    assert panel.editor is not None
    panel.edit_field("buffer_samples", "3")
    panel.edit_field("interval", "500")
    panel.apply(panel.persist)
    updated = saved(tmp_path)[key]
    assert updated.buffer_samples == 3
    assert updated.interval_ms == 500 and updated.machine_id == original.machine_id
    panel.edit(key, original)
    panel.apply(panel.persist, True)
    assert panel.notice and saved(tmp_path)[key] == updated
    panel.edit(key, updated)
    panel.apply(panel.persist, True)
    assert not saved(tmp_path) and sessions(tmp_path) == [name]
    with Reader(tmp_path, name) as r:
        assert r.read().machine.host == "sample"


def test_saved_preinstalled_path_upgrades_existing_profiles(tmp_path: Path) -> None:
    old = Machine(host="demo.invalid", metrics_only=True, version="old")
    with create_database(Catalog(tmp_path), BOOK) as db:
        handle = db.get_handle()
        with handle.transaction():
            fields = dict(MACHINE_FIELDS)
            del fields["collector_path"]
            del fields["buffer_samples"]
            handle.define_concept("Machine", fields)
            data = msgspec.to_builtins(old)
            del data["collector_path"]
            del data["buffer_samples"]
            key = handle.create_record("Machine", data)
    assert saved(tmp_path) == {key: old}
    profile = msgspec.structs.replace(
        old,
        buffer_samples=2,
        collector_path=str(PurePosixPath("/", "tools", "bin", "gadren")),
    )
    save(tmp_path, key, old, profile)
    assert saved(tmp_path) == {key: profile}
    save(tmp_path, key, profile, old)
    assert saved(tmp_path) == {key: old}


def test_panel_remote_and_ownership(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    calls = []

    def fake_ssh(host: str, command: str) -> list[str]:
        calls.append((host, command))
        return [sys.executable, "-m", "gadren.cli", "collect", "--protocol", "2"]

    monkeypatch.setattr("gadren.feed.ssh", fake_ssh)
    with Recorder(tmp_path, Machine(metrics_only=True)) as home:
        local = Live(tmp_path, home.name)
        sources = Sources(local, False)
        tab = cast("Binding", SimpleNamespace())
        panel: MachinePanel | LauncherPanel | None = MachinePanel(sources)

        def items() -> dict[str, Item]:
            assert panel is not None
            return {item.id: item for item in panel.form(tab)}

        try:
            assert panel is not None
            invoke(items()["add-machine"])
            path = str(PurePosixPath("/", "tools", "bin", "gadren"))
            invoke(items()["collector_path"], path)
            invoke(items()["save"])
            assert panel.notice and not calls
            invoke(items()["host"], "demo.invalid")
            invoke(items()["environment"], "a" * 32)
            invoke(items()["save"])
            assert panel.notice and not calls
            invoke(items()["environment"], "")
            invoke(items()["interval"], "500")
            invoke(items()["save"])
            assert not panel.notice and not calls
            [key] = panel.profiles
            assert "start-" + key not in items()
            panel = LauncherPanel(sources)
            panel.choose("demo.invalid")
            invoke(items()["start-" + key])
            assert not panel.notice
            monitor = sources.owned[key]
            name = monitor.name
            assert name is not None and name != home.name
            deadline = time.monotonic() + 8
            with Reader(tmp_path, name) as reader:
                while time.monotonic() < deadline and not reader.read().sample:
                    time.sleep(0.05)
                assert reader.read().sample
            assert calls == [("demo.invalid", f"{path} collect --protocol 2")]
            assert saved(tmp_path)[key].collector_path == path
            panel.refresh()
            assert "stop-" + key in items()
            assert sources.resolve(name).name == name
            assert sources.resolve(None) is local
            viewer = Sources(local, True)
            readonly = LauncherPanel(viewer)
            readonly.choose("demo.invalid")
            controls = [i.id for i in readonly.form(tab)]
            assert (
                "launch-gadren.tasks.list" in controls
                and "start-" + key not in controls
            )
            assert "add-machine" not in controls
            with pytest.raises(ValueError):
                viewer.start(key, panel.profiles[key])
            viewer.close()
            assert monitor.thread.is_alive()
            panel = None
            assert monitor.thread.is_alive()
        finally:
            sources.close()
        assert not monitor.thread.is_alive()
        with Reader(tmp_path, name) as reader:
            assert reader.read().status == "stopped"


def test_machine_menu(tmp_path: Path) -> None:
    import subprocess

    subprocess.run(
        [sys.executable, __file__, str(tmp_path)],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        check=True,
        timeout=25,
    )


def exercise(root: Path) -> None:
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.panels import (
        CPU,
        MEMORY,
        _state,
        graph_data,
        inspector_form,
        process_form,
    )

    with Recorder(root, Machine(host="remote.invalid")) as older:
        previous = Snapshot("past", 0, 1, 0, 800, 400, {555: Row(555, 88, "Previous")})
        older.append(difference(None, previous), "fixture", time.time() - 90)
    with (
        Recorder(root, Machine(interval_ms=10000)) as local,
        Recorder(root, Machine(host="remote.invalid", interval_ms=10000)) as remote,
    ):
        for rec, label in ((local, "Local"), (remote, "Remote")):
            snap = Snapshot("epoch", 0, 1, 0, 800, 400, {555: Row(555, 1212, label)})
            rec.append(difference(None, snap), "fixture")
        with mounted(root, local.name) as (desk, native, source):
            next(i for i in desk.host.menu() if i.label == "Machines").action()
            desk.host.module.run(native, desk.host, 0.9)
            from qt_page import Page

            from gadren.graph_controls import _open_sample
            from gadren.panel_state import CORES, LIST

            page = Page(list(desk.sessions.values())[-1])

            def pump() -> None:
                desk.host.tick()
                from PySide6.QtWidgets import QApplication

                QApplication.processEvents()

            page.click("add-machine")
            pump()
            assert "On" in page.control("metrics-only").text()
            page.click("metrics-only")
            pump()
            assert not "On" in page.control("metrics-only").text()
            page.click("metrics-only")
            pump()
            page.type_text("host", "test.invalid")
            path = str(PurePosixPath("/", "tools", "bin", "gadren"))
            page.type_text("collector_path", path)
            page.click("save")
            pump()
            assert [m.collector_path for m in saved(root).values()] == [path]
            assert not page.has("launch-" + LIST)
            next(i for i in desk.host.menu() if i.label == "Launcher").action()
            desk.host.module.run(native, desk.host, 0.4)
            launcher = list(desk.sessions.values())[-1]
            page = Page(launcher)
            picker = page.control("launcher-machine")
            assert (
                picker.count() == 3
            )  # local, one remote with two runs, saved-only host
            picker.activated.emit(picker.findText("test.invalid"))
            pump()
            assert page.has("no-recording") and not page.has("launch-" + LIST)
            picker = page.control("launcher-machine")
            picker.activated.emit(picker.findText("remote.invalid"))
            pump()
            page.click("launch-" + LIST)
            deadline = time.monotonic() + 4
            while (
                list(desk.sessions.values())[-1] is launcher
                and time.monotonic() < deadline
            ):
                pump()
                time.sleep(0.005)
            tab = list(desk.sessions.values())[-1]
            assert tab.params["recording"] == remote.name
            assert desk._pane_for(tab.id) == desk._pane_for(launcher.id)
            from gryth import ToolLink

            from gadren.launcher import LAUNCHER

            desk.open(ToolLink(LAUNCHER), region="compare")
            desk.host.module.run(native, desk.host, 0.4)
            comparison = list(desk.sessions.values())[-1]
            other = Page(comparison)
            box = other.control("launcher-machine")
            box.activated.emit(box.findText("remote.invalid"))
            pump()
            other.click("launch-" + CORES)
            cores = list(desk.sessions.values())[-1]
            assert cores.tool_id == CORES and cores.params["recording"] == remote.name
            assert desk._pane_for(cores.id) == desk._pane_for(tab.id)
            assert desk._pane_for(cores.id) != desk._pane_for(comparison.id)
            count = len(desk.sessions)
            other.click("launch-" + LIST)
            assert len(desk.sessions) == count
            pane = desk._pane_for(tab.id)
            assert pane and pane.selected == tab.id
            other.click("launch-" + CORES)
            assert len(desk.sessions) == count
            pane = desk._pane_for(cores.id)
            assert pane and pane.selected == cores.id
            desk.close(cores.id)
            desk.close(comparison.id)
            desk.workbench.select(tab.id)
            until = time.monotonic() + 4
            while time.monotonic() < until and _state(tab).latest is None:
                desk.delivery.drain()
                time.sleep(0.02)
            from gadren.chart import Series
            from gadren.process_list import ProcessRows

            data = next(i.value for i in process_form(tab) if i.id == "results")
            assert isinstance(data, ProcessRows)
            assert data.rows[0].name == "Remote"
            desk.open(data.link(0))
            detail = list(desk.sessions.values())[-1]
            desk.delivery.drain()
            ids = {i.id for i in inspector_form(detail)}
            desk.delivery.drain()
            assert detail.title == "Remote" and "inactive" in ids
            assert not {"grace", "force"}.intersection(ids)
            assert _state(detail).source is _state(tab).source
            assert _state(detail).source is not source

            def controls() -> dict[str, Item]:
                return {i.id: i for i in process_form(tab)}

            def wait_for(predicate: Callable[[], object]) -> None:
                deadline = time.monotonic() + 5
                while not predicate():
                    assert time.monotonic() < deadline, desk.errors
                    desk.delivery.drain()
                    desk.host.tick()
                    time.sleep(0.01)

            wait_for(lambda: controls()["timeline"].value == (1, 0))
            invoke(controls()["timeline"], 1)
            assert "loading" in controls()
            invoke(controls()["timeline"], 0)
            assert not _state(tab).loading and _state(tab).history is None
            invoke(controls()["timeline"], 1)
            wait_for(lambda: not _state(tab).loading)
            past = controls()["results"].value
            assert isinstance(past, ProcessRows)
            assert past.view.recording == older.name and not past.view.live()
            assert "boundary" in controls()["notice"].label
            assert past.view.version == data.view.version
            desk.open(past.link(0))
            prior = list(desk.sessions.values())[-1]
            desk.delivery.drain()
            wait_for(lambda: "process" in {i.id for i in inspector_form(prior)})
            info = {i.id: i for i in inspector_form(prior)}
            assert "Previous" in info["process"].label
            assert not {"grace", "force"}.intersection(info)
            invoke(info["timeline"], 0)
            desk.delivery.drain()
            # The same PID in another lifetime is outside this Inspector's range.
            assert (
                "Previous" in {i.id: i for i in inspector_form(prior)}["process"].label
            )
            assert not info["step-forward"].enabled
            invoke(controls()["timeline"], 0)
            result = controls()["results"].value
            assert (
                isinstance(result, ProcessRows) and result.view.recording == remote.name
            )
            assert not {"history", "local-time", "go"}.intersection(controls())
            invoke(controls()["step-back"])
            wait_for(lambda: not _state(tab).loading)
            for key, plugin, maximum in (
                ("cpu-chart", CPU, 100),
                ("mem-chart", MEMORY, 800),
            ):
                invoke(controls()[key])
                graph = list(desk.sessions.values())[-1]
                assert graph.tool_id == plugin
                assert _state(graph).source is _state(tab).source
                wait_for(
                    lambda: (
                        graph_data(graph)[1] is not None  # noqa: B023 - synchronous wait within this iteration
                    )
                )
                data_graph = graph_data(graph)[1]
                assert data_graph
                plot = data_graph.series
                assert isinstance(plot, Series)
                assert plot.maximum == maximum
                assert plot.times == (past.view.received,)
                history = _state(graph).history
                assert history is not None and history.recording == older.name
                assert history.sample is not None and not history.sample.rows
                past_view = _state(tab).history
                assert past_view is not None and past_view.recording == older.name
                invoke(controls()["timeline"], 0)
                assert _state(tab).history is None
                if plugin == MEMORY:
                    desk.close(tab.id)
                _open_sample(graph, _state(graph).source, plot.targets[0])
                if plugin == MEMORY:
                    tab = list(desk.sessions.values())[-1]
                    assert tab.tool_id == "gadren.tasks.list"
                wait_for(lambda: _state(tab).history is not None)  # noqa: B023 - synchronous wait
                past_view = _state(tab).history
                assert past_view is not None and past_view.recording == older.name
                assert _state(tab).source is _state(graph).source
                desk.close(graph.id)
            assert not desk.errors, desk.errors


if __name__ == "__main__":
    from pathlib import Path

    exercise(Path(sys.argv[1]))


def test_buffer_limits_distinguish_connections() -> None:
    from gadren.machines import connection_info

    first = connection_info(Machine(buffer_samples=1))
    second = connection_info(Machine(buffer_samples=256))
    assert first != second and "buffer 1" in first and "buffer 256" in second


@pytest.mark.parametrize(
    ("code", "message"), [(127, "Cannot start Gadren"), (255, "SSH failed")]
)
def test_retry_without_subscription(
    tmp_path: Path, monkeypatch: MonkeyPatch, code: int, message: str
) -> None:
    command = [sys.executable, "-c", f"raise SystemExit({code})"]
    monkeypatch.setattr("gadren.feed.ssh", lambda *args: command.copy())
    save(tmp_path, "", None, Machine(host="demo.invalid", metrics_only=True))
    with Recorder(tmp_path, Machine(metrics_only=True)) as home:
        sources = Sources(Live(tmp_path, home.name), False)
        try:
            panel = LauncherPanel(sources)
            panel.choose("demo.invalid")
            [key] = panel.profiles
            tab = cast("Binding", SimpleNamespace())
            invoke(next(item for item in panel.form(tab) if item.id == "start-" + key))
            monitor = sources.owned[key]
            deadline = time.monotonic() + 10
            while not monitor.retry_status and time.monotonic() < deadline:
                time.sleep(0.02)
            panel.refresh()
            assert any(
                item.id == "retry-" + key and message in item.label
                for item in panel.form(tab)
            )
            command[:] = [
                sys.executable,
                "-m",
                "gadren.cli",
                "collect",
                "--protocol",
                "2",
            ]
            while monitor.retry_status and time.monotonic() < deadline:
                time.sleep(0.02)
            panel.refresh()
            assert not monitor.retry_status
            assert not any(item.id == "retry-" + key for item in panel.form(tab))
        finally:
            sources.close()
