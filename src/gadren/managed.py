"""Standalone POSIX remote helper, launched only for managed environments."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import BinaryIO


def _digest(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        info = p.lstat()
        h.update(
            repr(
                (
                    str(p.relative_to(folder)),
                    info.st_mode,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                )
            ).encode()
        )
    return h.hexdigest()


def _private(path: Path) -> None:
    if sys.platform == "win32":
        raise RuntimeError("managed environments require a POSIX host")
    info = path.lstat()
    if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise PermissionError("untrusted location")


def _install(
    folder: Path, build: str, filename: str, checksum: str, source: BinaryIO
) -> None:
    if not re.fullmatch(
        r"gadren-" + re.escape(build) + r"-[a-zA-Z0-9_.-]+\.whl", filename
    ):
        raise ValueError("expected matching wheel")
    with tempfile.TemporaryDirectory(dir=folder.parent) as stage:
        wheel = Path(stage) / filename
        payload = source.read(64 * 1024 * 1024 + 1)
        if (
            len(payload) > 64 * 1024 * 1024
            or hashlib.sha256(payload).hexdigest() != checksum
        ):
            raise ValueError("invalid wheel transfer")
        wheel.write_bytes(payload)
        py = str(folder / "bin" / "python")
        try:
            subprocess.run(
                ["uv", "venv", "--python", sys.executable, str(folder)], check=True
            )
        except FileNotFoundError:
            subprocess.run([sys.executable, "-m", "venv", str(folder)], check=True)
            subprocess.run([py, "-m", "pip", "install", str(wheel)], check=True)
        else:
            subprocess.run(
                ["uv", "pip", "install", "--python", py, str(wheel)], check=True
            )
        result = subprocess.run(
            [py, "-I", "-B", "-m", "gadren.cli", "--version"],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
        )
        if result.stdout.strip() != build:
            raise ValueError("unexpected installed version")


def manage(
    base: Path,
    action: str,
    identity: str,
    build: str,
    filename: str = "",
    checksum: str = "",
    source: BinaryIO | None = None,
) -> None:
    if sys.platform == "win32":
        raise RuntimeError("managed environments require a POSIX host")
    import fcntl

    if sys.version_info < (3, 12):  # noqa: UP036 - remote bootstrap runs before installation
        raise RuntimeError("managed environments require Python 3.12 or newer")
    if not re.fullmatch("[0-9a-f]{32}", identity):
        raise ValueError("invalid environment ID")
    base.mkdir(mode=0o700, exist_ok=True)
    _private(base)
    folder = base / identity
    receipt = base / (identity + ".receipt")
    if action == "install":
        folder.mkdir(mode=0o700)
        # A collaborative umask (0002) must not make this receipt writable
        # by the group. Both launch and removal validate it with _private.
        fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("incomplete")
        try:
            _install(folder, build, filename, checksum, source or sys.stdin.buffer)
        except Exception:
            receipt.write_text("failed:" + _digest(folder))
            raise
        receipt.write_text("ready:" + _digest(folder))
        return
    _private(receipt)
    _private(folder)
    with receipt.open() as f:
        fcntl.flock(
            f, (fcntl.LOCK_SH if action == "run" else fcntl.LOCK_EX) | fcntl.LOCK_NB
        )
        status, _, digest = f.read().partition(":")
        if action == "run" and status == "ready" and digest == _digest(folder):
            os.set_inheritable(f.fileno(), True)
            py = str(folder / "bin" / "python")
            os.execv(
                py, [py, "-I", "-B", "-m", "gadren.cli", "collect", "--protocol", "2"]
            )
        elif (
            action == "remove"
            and status in ("ready", "failed")
            and digest == _digest(folder)
        ):
            if not shutil.rmtree.avoids_symlink_attacks:
                raise PermissionError("safe cleanup unavailable")
            shutil.rmtree(folder)
            receipt.unlink()
        else:
            raise ValueError("unverified environment")


if __name__ == "__main__":
    action, identity, build, *wheel = sys.argv[1:]
    filename, checksum = wheel if wheel else ("", "")
    manage(
        Path.home() / ".gadren-environments",
        action,
        identity,
        build,
        filename,
        checksum,
    )
