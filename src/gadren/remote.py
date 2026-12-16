"""Explicitly selected remote setup via the same SSH policy as capture."""

from __future__ import annotations

import hashlib
import re
import shlex
import subprocess
import uuid
from importlib.metadata import version
from importlib.resources import files
from typing import TYPE_CHECKING

from .feed import ssh

if TYPE_CHECKING:
    from pathlib import Path


def check_id(value: str) -> bool:
    return bool(re.fullmatch("[a-f0-9]{32}", value))


def _command(action: str, identity: str, *wheel: str) -> str:
    if not check_id(identity):
        raise ValueError("invalid environment ID")
    program = files("gadren").joinpath("managed.py").read_text()
    return shlex.join(
        ["python3", "-I", "-c", program, action, identity, version("gadren"), *wheel]
    )


def launcher(identity: str) -> str:
    return _command("run", identity)


def manage(host: str, environment: str, wheel: Path | None = None) -> int:
    action = "remove" if environment else "install"
    identity = environment or uuid.uuid4().hex
    print(f"Remote environment {identity}", flush=True)
    data = b""
    args = []
    if action == "install":
        if (
            not wheel
            or not wheel.name.startswith("gadren-" + version("gadren") + "-")
            or wheel.suffix != ".whl"
            or wheel.stat().st_size > 64 * 1024 * 1024
        ):
            raise ValueError("provide a matching Gadren wheel for the remote platform")
        data = wheel.read_bytes()
        args = [wheel.name, hashlib.sha256(data).hexdigest()]
    return subprocess.run(
        ssh(host, _command(action, identity, *args)), input=data, check=False
    ).returncode
