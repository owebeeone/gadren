"""Only a public key crosses the monitor/collector boundary."""

import base64
import hashlib
import os
import stat
import sys
from pathlib import Path

import msgspec
from nacl.public import PrivateKey, PublicKey, SealedBox


def _vault():
    # Explicit native backends. Do not accept an untrusted/plaintext fallback.
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring
    elif sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring as Keyring
    else:
        from keyring.backends.SecretService import Keyring
    return Keyring()


def key_id(public: bytes):
    return b"GDR1" + hashlib.blake2s(public, digest_size=16).digest()


def protect(public: bytes, boot: str, pid: int, birth: int, fields: dict) -> bytes:
    tag = key_id(public)
    payload = msgspec.msgpack.encode((tag, boot, pid, birth, fields))
    if len(payload) > 512 * 1024:
        raise OverflowError("process metadata too large")
    return tag + SealedBox(PublicKey(public)).encrypt(payload)


class Keys:
    def __init__(self, root: Path, vault=None):
        self.path = root / "monitor.pub"
        self.identity = root / "monitor.id"
        self.service = "Gadren.ProcessDetails.v1"
        self.vault = vault

    def _native(self):
        if self.vault is None:
            self.vault = _vault()
        return self.vault

    def _read(self):
        for p in (self.path.parent, self.path, self.identity):
            info = p.lstat()
            if p.is_symlink() or (
                os.name == "posix"
                and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022)
            ):
                raise ValueError("unsafe key location")
        key = self.path.read_bytes()
        if len(key) != 32 or key_id(key) != self.identity.read_bytes():
            raise ValueError("bad public key")
        return key

    def public(self) -> bytes:
        try:
            return self._read()
        except FileNotFoundError:
            if self.identity.exists() or self.path.exists():
                raise ValueError("incomplete key binding, recovery required") from None
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        private = PrivateKey.generate()
        key = bytes(private.public_key)
        value = base64.b64encode(bytes(private)).decode()
        self._native().set_password(self.service, key.hex(), value)
        # Publishing exclusively prevents a concurrent first launch replacing a key.
        try:
            with self.identity.open("xb") as f:
                f.write(key_id(key))
            with self.path.open("xb") as f:
                f.write(key)
        except FileExistsError:
            pass
        return self._read()

    def open(self, blob, boot, pid, birth):
        public = self._read()
        value = self._native().get_password(self.service, public.hex())
        if not value:
            raise ValueError("private key unavailable")
        private = PrivateKey(base64.b64decode(value, validate=True))
        if bytes(private.public_key) != public:
            raise ValueError("key mismatch")
        expected = key_id(public)
        if not blob.startswith(expected):
            raise ValueError("different encryption key")
        tag, host, target, token, data = msgspec.msgpack.decode(
            SealedBox(private).decrypt(blob[len(expected) :])
        )
        if tag != expected:
            raise ValueError("invalid protected header")
        if (host, target, token) != (boot, pid, birth):
            raise ValueError("wrong process")
        return data
