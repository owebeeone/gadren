"""Never contact a host or installer. Exercise the isolated management routine."""

import hashlib
import io
import os
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX bootstrap")
from gadren import managed


def setup_fake(tmp_path, uid):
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


def test_install_lifecycle(tmp_path, monkeypatch):
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            raise FileNotFoundError
        return SimpleNamespace(stdout="1")

    monkeypatch.setattr(managed.subprocess, "run", fake)
    uid = "a" * 32
    with pytest.raises(ValueError):
        managed.manage(tmp_path, "install", "../other", "1")
    setup_fake(tmp_path, uid)
    assert calls[0][0] == "uv" and any("pip" in c for c in calls)
    with pytest.raises(FileExistsError):
        setup_fake(tmp_path, uid)
    managed.manage(tmp_path, "remove", uid, "1")
    assert not (tmp_path / uid).exists()


def test_failed_setup_and_ownership(tmp_path, monkeypatch):
    import fcntl
    import subprocess

    def interrupted(*args, **kwargs):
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
