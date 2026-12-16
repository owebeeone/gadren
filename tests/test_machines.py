"""Use a local TAUT producer as SSH and independent Gyldan recordings."""

import os
import sys
import time
from types import SimpleNamespace

import pytest

from gadren.live import Live
from gadren.machines import MachinePanel, Sources, saved
from gadren.store import Machine, Reader, Recorder, sessions


def test_saved_machines(tmp_path):
    with Recorder(tmp_path, Machine(host="sample", age=3600)) as recorder:
        name = recorder.name
    sources = Sources(Live(tmp_path, name), False)
    panel = MachinePanel(sources)
    assert len(panel.recordings) == 1
    panel.edit(machine=panel.recordings[0][1])
    panel.editor.host = "-bad"
    panel.apply(panel.persist)
    assert panel.notice and not saved(tmp_path)
    panel.editor.host = "test@fixture.invalid"
    panel.editor.environment = "not-an-environment"
    panel.apply(panel.persist)
    assert panel.notice and not saved(tmp_path)
    panel.editor.environment = "a" * 32
    panel.apply(panel.persist)
    assert not panel.notice
    [(key, original)] = saved(tmp_path).items()
    assert original.host == "test@fixture.invalid" and original.age == 3600
    assert original.environment == "a" * 32
    panel.edit(key, original)
    panel.editor.interval = "500"
    panel.apply(panel.persist)
    updated = saved(tmp_path)[key]
    assert updated.interval_ms == 500 and updated.machine_id == original.machine_id
    panel.edit(key, original)
    panel.apply(panel.persist, True)
    assert panel.notice and saved(tmp_path)[key] == updated
    panel.edit(key, updated)
    panel.apply(panel.persist, True)
    assert not saved(tmp_path) and sessions(tmp_path) == [name]
    with Reader(tmp_path, name) as r:
        assert r.read().machine.host == "sample"


def test_panel_remote_and_ownership(tmp_path, monkeypatch):
    calls = []

    def fake_ssh(host, command):
        calls.append((host, command))
        return [sys.executable, "-m", "gadren.cli", "collect", "--protocol", "2"]

    monkeypatch.setattr("gadren.feed.ssh", fake_ssh)
    with Recorder(tmp_path, Machine(metrics_only=True)) as home:
        local = Live(tmp_path, home.name)
        sources = Sources(local, False)
        opened = []
        tab = SimpleNamespace(desk=SimpleNamespace(open=opened.append))
        panel = MachinePanel(sources)

        def items():
            return {item.id: item for item in panel.form(tab)}

        try:
            items()["add-machine"].action()
            items()["host"].action("demo.invalid")
            items()["interval"].action("500")
            items()["save"].action()
            assert not panel.notice and not calls
            [key] = panel.profiles
            items()["start-" + key].action()
            assert not panel.notice and not opened
            monitor = sources.owned[key]
            name = monitor.name
            assert name != home.name
            deadline = time.monotonic() + 8
            with Reader(tmp_path, name) as reader:
                while time.monotonic() < deadline and not reader.read().sample:
                    time.sleep(0.05)
                assert reader.read().sample
            assert calls == [("demo.invalid", "gadren collect --protocol 2")]
            items()["open-" + name].action()
            [link] = opened
            assert sources.resolve(link.params["recording"]).name == name
            assert sources.resolve(None) is local
            viewer = Sources(local, True)
            controls = [i.id for i in MachinePanel(viewer).form(tab)]
            assert "open-" + name in controls and "start-" + key not in controls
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


@pytest.mark.parametrize("backend", ["qt6", "tk"])
def test_machine_menu(tmp_path, backend):
    import subprocess

    if (
        backend == "tk"
        and sys.platform.startswith("linux")
        and not os.getenv("DISPLAY")
    ):
        pytest.skip("Tk requires a display")
    subprocess.run(
        [sys.executable, __file__, str(tmp_path), backend],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        check=True,
        timeout=25,
    )


def exercise(root, backend):
    from gadren.desktop import mounted
    from gadren.model import Row, Snapshot, difference
    from gadren.panels import _state, inspector_form, process_form

    if backend == "tk":
        import tkinter

        loader = tkinter.Tk.loadtk

        def invisible(self, *args, **kwargs):
            loader(self, *args, **kwargs)
            self.attributes("-alpha", 0.0)

        tkinter.Tk.loadtk = invisible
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
        with mounted(root, local.name, backend) as (desk, native, source):
            next(i for i in desk.host.menu() if i.label == "Machines").action()
            desk.host.module.run(native, desk.host, 0.9)
            page = next(
                v
                for v in desk.host.views.values()
                if "add-machine" in getattr(v, "items", {})
            )
            page.invoke("add-machine")
            desk.host.tick()
            page.invoke("host", "test.invalid")
            page.invoke("save")
            desk.host.tick()
            assert len(saved(root)) == 1
            assert "open-" + older.name not in page.items
            assert len([i for i in page.items if i.startswith("open-")]) == 2
            page.invoke("open-" + remote.name)
            tab = list(desk.sessions.values())[-1]
            assert tab.params["recording"] == remote.name
            until = time.monotonic() + 4
            while time.monotonic() < until and _state(tab).latest is None:
                desk.delivery.drain()
                time.sleep(0.02)
            data = next(i.value for i in process_form(tab) if i.id == "results")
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

            def controls():
                return {i.id: i for i in process_form(tab)}

            controls()["earlier"].action()
            past = controls()["results"].value
            assert past.view.recording == older.name and not past.view.live()
            assert "boundary" in controls()["notice"].label
            assert past.view.version == data.view.version
            desk.open(past.link(0))
            prior = list(desk.sessions.values())[-1]
            desk.delivery.drain()
            info = {i.id: i for i in inspector_form(prior)}
            assert "Previous" in info["process"].label
            assert not {"grace", "force"}.intersection(info)
            info["latest"].action()
            desk.delivery.drain()
            assert "absent" in {i.id for i in inspector_form(prior)}
            controls()["latest"].action()
            assert controls()["results"].value.view.recording == remote.name
            controls()["history"].action()
            controls()["local-time"].action("invalid")
            controls()["go"].action()
            assert "notice" in controls() and not _state(tab).history
            controls()["local-time"].action(
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(past.view.received))
            )
            controls()["go"].action()
            assert controls()["results"].value.view.recording == older.name
            assert "local-time" not in controls()
            assert not desk.errors, desk.errors


if __name__ == "__main__":
    from pathlib import Path

    exercise(Path(sys.argv[1]), sys.argv[2])
