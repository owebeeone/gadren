import pytest

from gadren.protection import Keys, protect


class Vault:
    value = None

    def get_password(self, *args):
        return self.value

    def set_password(self, service, user, value):
        self.value = value


def test_encryption_and_lost_key(tmp_path):
    vault = Vault()
    keys = Keys(tmp_path, vault)
    public = keys.public()
    data = {"environment": {"PROBE": "GadrenFakeSecret"}}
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


def test_collector_through_journal(tmp_path, capsys):
    import io
    import mmap

    from gadren.collector import Sampler
    from gadren.model import difference
    from gadren.protocol import receive, send
    from gadren.store import Machine, Reader, Recorder

    vault = Vault()
    keys = Keys(tmp_path, vault)
    marker = "OnlyASyntheticTestCredential_2341"
    fields = {"environment": {"FAKE": marker}, "arguments": [marker], "path": marker}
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


def test_locked_vault(tmp_path):
    class Locked(Vault):
        def set_password(self, *args):
            raise PermissionError

    with pytest.raises(PermissionError):
        Keys(tmp_path, Locked()).public()
    assert not (tmp_path / "monitor.pub").exists()


def test_missing_public_key_requires_recovery(tmp_path):
    vault = Vault()
    keys = Keys(tmp_path, vault)
    keys.public()
    prev = vault.value
    keys.path.unlink()
    with pytest.raises(ValueError):
        keys.public()
    assert vault.value == prev
