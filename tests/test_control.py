from __future__ import annotations

import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from gadren.collector import Sampler
from gadren.control import act
from gadren.store import Machine, View

if TYPE_CHECKING:
    from pathlib import Path

    from pytest import MonkeyPatch

    from gadren.model import Row


def test_binding() -> None:
    with subprocess.Popen(
        [sys.executable, "-I", "-c", "import time; time.sleep(15)"], env={}
    ) as child:
        try:
            sampler = Sampler()
            sample = sampler.sample()
            row = sample.rows[child.pid]

            def view(offset: int = 0) -> View:
                return View(
                    Machine(),
                    "recording",
                    sample,
                    2,
                    time.time(),
                    sampler.boot,
                    offset=offset,
                )

            with pytest.raises(ValueError):
                act(view(1), child.pid, row.birth, confirmed=True)
            with pytest.raises(ValueError):
                act(view(), child.pid, row.birth + 1, confirmed=True)
            with pytest.raises(ValueError):
                act(view(), child.pid, row.birth, force=True)
            with pytest.raises(ValueError):
                act(view(), child.pid, row.birth)
            assert child.poll() is None
            if sys.platform == "win32":
                act(view(), child.pid, row.birth, force=True, confirmed=True)
            else:
                act(view(), child.pid, row.birth, confirmed=True)
            child.wait(timeout=2)
        finally:
            if child.poll() is None:
                child.terminate()


def test_force_and_reused_identity(tmp_path: Path) -> None:
    import msgspec

    from gadren.live import Live
    from gadren.model import difference
    from gadren.panels import State
    from gadren.store import Recorder

    with subprocess.Popen(
        [sys.executable, "-I", "-c", "import time; time.sleep(15)"], env={}
    ) as child:
        try:
            sampler = Sampler()
            sample = sampler.sample()
            row = sample.rows[child.pid]
            with Recorder(tmp_path, Machine()) as rec:
                rec.append(difference(None, sample), sampler.boot)
                view = View(
                    Machine(), "recording", sample, 2, time.time(), sampler.boot
                )
                s = State(Live(tmp_path, rec.name), latest=view)
                for force in (False, True):
                    s.action(view, row, force, lambda *_: False)
                    assert not s.notice and child.poll() is None
                replacement = msgspec.structs.replace(
                    row, birth=row.birth + 1, cpu=None
                )
                updated = msgspec.structs.replace(
                    sample,
                    seq=1,
                    clock=sample.clock + 1,
                    rows=sample.rows | {row.pid: replacement},
                )

                def replace_before_confirm(target: Row, force: bool) -> bool:
                    assert target == row and force
                    rec.append(difference(sample, updated), sampler.boot)
                    return True

                s.action(view, row, True, replace_before_confirm)
                assert "refused" in s.notice and child.poll() is None
                s.seek(1)
                assert s.blocked
                s.seek(0)
                assert not s.blocked
            act(view, child.pid, row.birth, force=True, confirmed=True)
            child.wait(timeout=2)
        finally:
            if child.poll() is None:
                child.terminate()


def test_denied_never_escalates(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    from gadren.live import Live
    from gadren.model import Row, Snapshot, difference
    from gadren.panels import State
    from gadren.store import Reader, Recorder

    attempts = []

    def deny(view: View, pid: int, birth: int, *, force: bool, confirmed: bool) -> None:
        attempts.append(force)
        raise PermissionError

    monkeypatch.setattr("gadren.panel_state.act", deny)
    row = Row(9, 1, "fictional")
    snap = Snapshot("a", 0, 1, 0, 100, 50, {9: row})
    with Recorder(tmp_path, Machine()) as rec:
        rec.append(difference(None, snap), "boot")
        with Reader(tmp_path, rec.name) as reader:
            v = reader.read()
        s = State(Live(tmp_path, rec.name), latest=v)
        s.action(v, row, False, lambda *_: True)
        assert "PermissionError" in s.notice and attempts == [False]
        s.seek(v.version)
        s.action(v, row, False, lambda *_: True)
        assert attempts == [False]
