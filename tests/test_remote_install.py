"""Use a temporary home, offline package cache and a local SSH substitute."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from gadren.store import Reader, sessions


@pytest.mark.skipif(
    os.name == "nt" or not os.environ.get("GADREN_TEST_WHEEL"),
    reason="needs POSIX, a built wheel and populated uv cache",
)
def test_offline_setup(tmp_path: Path) -> None:
    cache = subprocess.check_output(["uv", "cache", "dir"], text=True).strip()
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        UV_OFFLINE="1",
        PIP_NO_INDEX="1",
        UV_CACHE_DIR=cache,
        UV_LINK_MODE="copy",
    )
    ssh = tmp_path / "ssh"
    shell = shutil.which("sh")
    assert shell is not None
    ssh.write_text("#!" + shell + '\nfor last do :; done\nexec sh -c "$last"\n')
    ssh.chmod(0o700)
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    assert shutil.which("ssh", path=env["PATH"]) == str(ssh)

    def invoke(mode: str, *options: str) -> str:
        return subprocess.check_output(
            ["gadren", mode, "--ssh", "fixture.invalid", *options],
            text=True,
            env=env,
            timeout=45,
        )

    wheel = Path(env["GADREN_TEST_WHEEL"]).resolve()
    answer = invoke("install", "--wheel", str(wheel))
    match = re.search(r"Remote environment ([0-9a-f]{32})", answer)
    assert match is not None
    identity = match[1]
    root = tmp_path / "recordings"
    invoke(
        "monitor",
        "--environment",
        identity,
        "--metrics-only",
        "--count",
        "2",
        "--store",
        str(root),
    )
    with Reader(root, sessions(root)[0]) as reader:
        sample = reader.read().sample
        assert sample is not None and sample.seq == 1
    invoke("remove", "--environment", identity)
    assert not (tmp_path / ".gadren-environments" / identity).exists()
