"""Use a temporary home, offline package cache and a local SSH substitute."""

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
def test_offline_setup(tmp_path):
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
    ssh.write_text(
        "#!" + shutil.which("sh") + '\nfor last do :; done\nexec sh -c "$last"\n'
    )
    ssh.chmod(0o700)
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    assert shutil.which("ssh", path=env["PATH"]) == str(ssh)

    def invoke(mode, *options):
        return subprocess.check_output(
            ["gadren", mode, "--ssh", "fixture.invalid", *options],
            text=True,
            env=env,
            timeout=45,
        )

    wheel = Path(env["GADREN_TEST_WHEEL"]).resolve()
    answer = invoke("install", "--wheel", str(wheel))
    identity = re.search(r"Remote environment ([0-9a-f]{32})", answer)[1]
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
        assert reader.read().sample.seq == 1
    invoke("remove", "--environment", identity)
    assert not (tmp_path / ".gadren-environments" / identity).exists()
