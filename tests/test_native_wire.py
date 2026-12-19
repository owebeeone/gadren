"""Compare the packaged collectors with the reference TAUT codec."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest
from nacl.public import PrivateKey

from gadren import protocol
from gadren.collector import Sampler
from gadren.model import reduce_batch

pytestmark = pytest.mark.skipif(
    sys.platform not in ("linux", "win32"), reason="native TAUT collector"
)


def test_native_codec() -> None:
    from gadren import _capture

    state = None
    session = _capture.create("fixture")
    for _ in range(3):
        raw = _capture.sample(session)
        batch = protocol.decode_batch(raw)
        state = reduce_batch(state, batch)
        stream = io.BytesIO()
        protocol.send(stream, batch)
        stream.seek(0)
        parts = []
        while stream.tell() < len(stream.getvalue()):
            parts.append(protocol._read(stream, "Part")["data"])
        assert raw == b"".join(parts)
    assert state is not None
    own = state.rows[os.getpid()]
    assert own.username and own.cpu is not None
    if sys.platform == "linux":
        assert own.uid == os.geteuid()
        assert own.netns in state.namespaces
    assert state.cpu_per_core
    assert state.system_io.network_bytes_received is not None


def test_native_protected_details() -> None:
    sampler = Sampler(
        bytes(PrivateKey.generate().public_key),
        details=lambda pid, birth: {"path": "fixture"},
    )
    assert sampler.native is not None
    first = sampler.sample().rows[os.getpid()]
    second = sampler.sample().rows[os.getpid()]
    assert first.detail == "protected" and first.sealed
    assert first.sealed == second.sealed


def test_native_pipe(tmp_path: Path) -> None:
    # Reject an accidental return to Python encoding after the handshake.
    script = """
import sys
from gadren import feed, protocol
def unexpected(*args, **kwargs):
    raise AssertionError("Python hot path")
protocol.send = feed.capture = unexpected
feed.serve(sys.stdin.buffer, sys.stdout.buffer)
"""
    start = io.BytesIO()
    protocol.start(start, b"", 250, buffer_samples=2)
    with subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=tmp_path,
    ) as child:
        assert child.stdin and child.stdout
        try:
            child.stdin.write(start.getvalue())
            child.stdin.close()
            hello = protocol.read_hello(child.stdout, 250)
            state = None
            for seq in range(3):
                state = reduce_batch(state, protocol.receive(child.stdout))
                assert state.epoch == hello["epoch"] and state.seq == seq
                assert state.rows[child.pid].ppid == os.getpid()
        finally:
            child.stdout.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
