from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from gadren.protection import Keys, protect

if TYPE_CHECKING:
    from pathlib import Path

    from pytest import CaptureFixture

    from gadren._types import ProcessDetails


class Vault:
    value: str | None = None

    def get_password(self, *args: str) -> str | None:
        return self.value

    def set_password(self, service: str, user: str, value: str) -> None:
        self.value = value


def test_encryption_and_lost_key(tmp_path: Path) -> None:
    vault = Vault()
    keys = Keys(tmp_path, vault)
    public = keys.public()
    if os.name == "posix":
        for path in (keys.identity, keys.path):
            assert path.stat().st_mode & 0o077 == 0
    data: ProcessDetails = {"environment": {"PROBE": "GadrenFakeSecret"}}
    blob = protect(public, "boot", 45, 1234, data)
    assert b"GadrenFakeSecret" not in blob
    assert keys.open(blob, "boot", 45, 1234) == data
    with pytest.raises(ValueError):
        keys.open(blob, "boot", 45, 6543)
    vault.value = None
    assert keys.public() == public
    with pytest.raises(ValueError):
        keys.open(blob, "boot", 45, 1234)
    assert vault.value is None


def test_collector_through_journal(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    import io
    import mmap

    from gadren.collector import Sampler
    from gadren.model import difference
    from gadren.protocol import receive, send
    from gadren.store import Machine, Reader, Recorder

    vault = Vault()
    keys = Keys(tmp_path, vault)
    marker = "OnlyASyntheticTestCredential_2341"
    fields: ProcessDetails = {
        "environment": {"FAKE": marker},
        "arguments": [marker],
        "path": marker,
    }
    sampler = Sampler(
        keys.public(),
        adapter=lambda: [(27, 32, 8, 24, 1, b"example")],
        details=lambda *args: fields,
    )
    sample = sampler.sample()
    stream = io.BytesIO()
    send(stream, difference(None, sample))
    assert marker.encode() not in stream.getvalue()
    with Recorder(tmp_path, Machine()) as rec:
        rec.append(receive(io.BytesIO(stream.getvalue())), sampler.boot)
        sampler.adapter = lambda: [(28, 33, 10, 18, 1, b"two")]
        rec.append(difference(sample, sampler.sample()), sampler.boot)
    with Reader(tmp_path, rec.name) as reader:
        v = reader.read()
        assert keys.open(v.exits[27].sealed, v.boot, 27, 32) == fields
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.stat().st_size:
            with (
                path.open("rb") as file,
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                assert data.find(marker.encode()) < 0
    assert marker not in str(capsys.readouterr())


def test_locked_vault(tmp_path: Path) -> None:
    class Locked(Vault):
        def set_password(self, *args: str) -> None:
            raise PermissionError

    with pytest.raises(PermissionError):
        Keys(tmp_path, Locked()).public()
    assert not (tmp_path / "monitor.pub").exists()


def test_missing_public_key_requires_recovery(tmp_path: Path) -> None:
    vault = Vault()
    keys = Keys(tmp_path, vault)
    keys.public()
    prev = vault.value
    keys.path.unlink()
    with pytest.raises(ValueError):
        keys.public()
    assert vault.value == prev
