"""Never contact a host or installer. Exercise the isolated management routine."""

from __future__ import annotations

import hashlib
import io
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from pytest import MonkeyPatch

if sys.platform == "win32":
    pytest.skip("POSIX bootstrap", allow_module_level=True)
from gadren import managed


def setup_fake(tmp_path: Path, uid: str) -> None:
    data = b"dummy"
    managed.manage(
        tmp_path,
        "install",
        uid,
        "1",
        "gadren-1-py3-none-any.whl",
        hashlib.sha256(data).hexdigest(),
        io.BytesIO(data),
    )


def test_install_lifecycle(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    calls = []

    def fake(cmd: list[str], **kw: Any) -> SimpleNamespace:
        calls.append(cmd)
        if len(calls) == 1:
            raise FileNotFoundError
        return SimpleNamespace(stdout="1")

    monkeypatch.setattr(managed.subprocess, "run", fake)
    uid = "a" * 32
    with pytest.raises(ValueError):
        managed.manage(tmp_path, "install", "../other", "1")
    setup_fake(tmp_path, uid)
    assert (tmp_path / (uid + ".receipt")).stat().st_mode & 0o077 == 0
    assert calls[0][0] == "uv" and any("pip" in c for c in calls)
    with pytest.raises(FileExistsError):
        setup_fake(tmp_path, uid)
    managed.manage(tmp_path, "remove", uid, "1")
    assert not (tmp_path / uid).exists()


def test_failed_setup_and_ownership(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    import fcntl
    import subprocess

    def interrupted(*args: object, **kwargs: object) -> None:
        raise subprocess.CalledProcessError(1, "installer")

    monkeypatch.setattr(managed.subprocess, "run", interrupted)
    uid = "b" * 32
    with pytest.raises(subprocess.CalledProcessError):
        setup_fake(tmp_path, uid)
    with pytest.raises(ValueError):
        managed.manage(tmp_path, "run", uid, "1")
    with (tmp_path / (uid + ".receipt")).open() as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        with pytest.raises(BlockingIOError):
            managed.manage(tmp_path, "remove", uid, "1")
    managed.manage(tmp_path, "remove", uid, "1")
    uid = "c" * 32
    monkeypatch.setattr(
        managed.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="1")
    )
    setup_fake(tmp_path, uid)
    (tmp_path / uid / "extra").write_text("keep")
    with pytest.raises(ValueError):
        managed.manage(tmp_path, "remove", uid, "1")
    assert (tmp_path / uid / "extra").read_text() == "keep"
