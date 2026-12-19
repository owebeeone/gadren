from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from gadren.store import Reader, sessions

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pytest import MonkeyPatch


@pytest.mark.parametrize("remote", [False, True])
def test_installed_monitor(tmp_path: Path, remote: bool) -> None:
    root = tmp_path / "data"
    args = [
        "gadren",
        "monitor",
        "--store",
        str(root),
        "--metrics-only",
        "--count",
        "3",
        "--buffer-samples",
        "2",
        "--interval",
        "0.25",
    ]
    env = dict(os.environ)
    if remote:
        if os.name == "nt":
            pytest.skip("POSIX SSH stand-in")
        ssh = tmp_path / "ssh"
        shell = shutil.which("sh")
        assert shell is not None
        ssh.write_text(
            "#!"
            + shell
            + '\nfor last do :; done\n[ "$last" = "gadren collect --protocol 2" ] || exit 43\nexec gadren collect --protocol 2\n'
        )
        ssh.chmod(0o700)
        env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
        args.extend(["--ssh", "test@nonexistent.invalid"])
    result = subprocess.run(
        args, env=env, timeout=12, stdout=subprocess.PIPE, check=True
    )
    assert result.returncode == 0
    with Reader(root, sessions(root)[0]) as reader:
        v = reader.read()
        assert v.machine.buffer_samples == 2
        assert v.status == "stopped"
        assert v.sample is not None
        assert len(v.sample.rows) > 0 and v.sample.seq == 2
        assert v.sample.cpu_per_core
        assert any(p.ppid is not None for p in v.sample.rows.values())
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            assert any(p.pgid is not None for p in v.sample.rows.values())
        assert all(0 <= value <= 100 for value in v.sample.cpu_per_core)
        first = reader.read(2).sample
        assert first is not None
        assert first.seq == 0 and first.cpu_per_core
        assert not any(row.sealed for row in v.sample.rows.values())


@pytest.mark.skipif(os.name == "nt", reason="POSIX SSH stand-in")
def test_lost_batch_and_fresh_epoch(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    from gadren.feed import Monitor
    from gadren.store import Machine

    path = tmp_path / "first"
    monkeypatch.setenv("FAKE_FIRST", str(path))
    shim = tmp_path / "shim.py"
    shim.write_text("""
import os,sys
from pathlib import Path
from gadren import protocol
from gadren.model import Row,Snapshot,difference
first=Path(os.environ["FAKE_FIRST"])
key=protocol.read_start(sys.stdin.buffer)
assert not key['key']
epoch='second' if first.exists() else 'first'
first.touch()
out=sys.stdout.buffer
protocol.hello(out,epoch,'boot','0.1.0',250,'test')
snap=Snapshot(epoch,0,1,0,100,50,{5:Row(5,1,"fake")})
protocol.send(out,difference(None,snap))
if epoch=='first':
    protocol.send(out,difference(snap,Snapshot(epoch,2,3,0,100,50,{})))
""")
    monkeypatch.setattr("gadren.feed.ssh", lambda *args: [sys.executable, str(shim)])
    monitor = Monitor(
        tmp_path / "store",
        Machine(host="fixture", interval_ms=250, metrics_only=True),
        2,
    )
    try:
        name = monitor.start()
        monitor.thread.join(timeout=10)
        assert not monitor.thread.is_alive() and monitor.error is None
        with Reader(monitor.root, name) as reader:
            v = reader.read()
            assert v.sample is not None
            assert v.sample.epoch == "second" and v.gap and v.gaps == 1
            previous = reader.read(1).sample
            assert previous is not None and previous.epoch == "first"
            assert not v.exits and not reader.read(2).sample
    finally:
        monitor.close()


def test_cli_monitor_ownership(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    import sys

    from gadren import cli, desktop

    starts: list[str] = []

    def viewer(root: Path, name: str, plugins: Sequence[str], view_only: bool) -> int:
        assert view_only == bool(starts)
        with Reader(root, name) as reader:
            starts.append(reader.read().status)
        return 0

    monkeypatch.setattr(desktop, "run", viewer)
    monkeypatch.setattr(
        sys, "argv", ["gadren", "--metrics-only", "--store", str(tmp_path)]
    )
    assert cli.main() == 0
    recording = sessions(tmp_path)
    assert len(recording) == 1
    monkeypatch.setattr(sys, "argv", ["gadren", "view", "--store", str(tmp_path)])
    assert cli.main() == 0
    assert sessions(tmp_path) == recording
    assert starts[-1] == "stopped"


def test_reuse_machine(tmp_path: Path) -> None:
    from gadren.store import Machine, Recorder

    with Recorder(
        tmp_path, Machine(metrics_only=True, bucket=60, interval_ms=500)
    ) as rec:
        name = rec.name
    launched = subprocess.check_output(
        [
            "gadren",
            "monitor",
            "--store",
            str(tmp_path),
            "--from-session",
            name,
            "--count",
            "1",
        ],
        text=True,
        timeout=10,
    ).strip()
    assert launched != name
    with Reader(tmp_path, launched) as reader:
        state = reader.read()
        assert state.machine.bucket == 60 and state.machine.interval_ms == 500
        assert state.machine.metrics_only
