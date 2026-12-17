"""SSH destination policy and launchers for preinstalled and managed collectors."""

from __future__ import annotations

import hashlib
import re
import shlex
import subprocess
import uuid
from importlib.metadata import version
from importlib.resources import files
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def destination(value: str) -> str:
    if not re.fullmatch(r"(?:[\w.][\w.-]*@)?[\w][\w.-]*", value, flags=re.ASCII):
        raise ValueError("use an SSH host alias or [user@]hostname")
    return value


def ssh(host: str, command: str) -> list[str]:
    return [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=10",
        "--",
        destination(host),
        command,
    ]


def check_id(value: str) -> bool:
    return bool(re.fullmatch("[a-f0-9]{32}", value))


def _command(action: str, identity: str, *wheel: str) -> str:
    if not check_id(identity):
        raise ValueError("invalid environment ID")
    program = files("gadren").joinpath("managed.py").read_text()
    return shlex.join(
        ["python3", "-I", "-c", program, action, identity, version("gadren"), *wheel]
    )


def collector_path(value: str) -> str:
    """Accept one installed executable, never a shell command or arguments."""
    # OpenSSH sends a command string to the login shell. Restrict it to
    # literal path components understood by POSIX shells and Windows cmd.
    windows = re.match(r"^[A-Za-z]:[\\/]", value) is not None
    path = value.replace("\\", "/") if windows else value
    parts = path[3 if windows else 1 :].split("/")
    if (
        (not windows and not path.startswith("/"))
        or (parts[-1].lower() != "gadren.exe" if windows else parts[-1] != "gadren")
        or any(
            part in (".", "..") or not re.fullmatch(r"[a-zA-Z0-9_.+-]+", part)
            for part in parts
        )
    ):
        raise ValueError(
            "Expected an absolute path to gadren or gadren.exe without spaces."
        )
    return path


def check_source(host: str, environment: str, path: str) -> None:
    if host:
        destination(host)
    elif environment or path:
        raise ValueError("A remote collector requires an SSH destination.")
    if environment and path:
        raise ValueError("Choose either a collector path or a managed environment.")
    if environment and not check_id(environment):
        raise ValueError("Invalid managed environment ID.")
    if path:
        collector_path(path)


def launcher(identity: str, path: str = "") -> str:
    if identity:
        if path:
            raise ValueError("Choose either a collector path or a managed environment.")
        return _command("run", identity)
    executable = collector_path(path) if path else "gadren"
    return f"{executable} collect --protocol 2"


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
