"""A readable stat value of zero and a missing identity have different lifetimes."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psutil
import pytest

from gadren import collector
from gadren.model import LINUX_BOOT_TICK, Row, Snapshot, difference, reduce_batch


def test_boot_tick_and_pid_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    fields = [b"0"] * 20
    monkeypatch.setattr(collector, "_linux_stat", lambda pid: fields)
    process = psutil.Process()
    token = collector.process_birth(process)
    assert token == LINUX_BOOT_TICK > 1
    original = Row(process.pid, token, "early")

    def observed(seq: int, row: Row) -> Snapshot:
        return Snapshot("test", seq, seq + 1, 0, 1, 1, {row.pid: row})

    first = observed(0, original)
    second = observed(1, original)
    continued = difference(first, second)
    assert not continued.adds and not continued.exits
    fields[19] = b"1"
    assert collector.process_birth(process) == 1
    replacement = observed(2, Row(process.pid, 1, "later"))
    reused = difference(second, replacement)
    assert reused.exits == [(process.pid, token)]
    assert reduce_batch(second, reused) == replacement
    with pytest.raises(ValueError):
        collector._linux_birth(str(token).encode())


@pytest.mark.skipif(
    sys.platform != "linux", reason="needs Linux procfs and native wheel"
)
def test_kernel_birth_matches_collector() -> None:
    # Some hosts have no such processes. The fixture above covers those hosts.
    sampler = collector.Sampler()
    first = sampler.native_batch()
    second = sampler.native_batch()
    again = {row.pid for row in second.adds}
    for row in first.adds:
        try:
            stat = (Path(os.sep, "proc", str(row.pid)) / "stat").read_bytes()
        except OSError:
            continue
        if stat.rsplit(b")", 1)[1].split()[19] == b"0":
            assert row.birth == LINUX_BOOT_TICK
            assert row.pid not in again
