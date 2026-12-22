from __future__ import annotations

import os
import sys
import time

import psutil
import pytest

from gadren.collector import Sampler


@pytest.mark.skipif(sys.platform != "win32", reason="Windows snapshot creation times")
def test_restricted_process_keeps_snapshot_identity() -> None:
    sampler = Sampler()
    first = sampler.sample()
    second = sampler.sample()
    for pid, row in first.rows.items():
        if row.name != "Restricted" or pid not in second.rows:
            continue
        try:
            created = psutil.Process(pid).create_time()
        except psutil.Error:
            continue
        if created <= 0 or created >= first.wall / 1e9:
            continue
        # psutil exposes Unix seconds, while the collector preserves FILETIME ticks.
        assert abs(row.birth / 1e7 - 11644473600 - created) < 0.00001
        assert second.rows[pid].birth == row.birth
        assert row.username is None and row.rss is None
        return
    pytest.skip("No persistent restricted process with a visible creation time")


def test_live_inventory_without_details() -> None:
    sampler = Sampler()
    a = sampler.sample()
    time.sleep(0.03)
    b = sampler.sample()
    rss = b.rows[os.getpid()].rss
    assert rss is not None and rss > 0
    assert a.rows[os.getpid()].birth == b.rows[os.getpid()].birth > 0
    assert b.rows[os.getpid()].cpu is not None
    assert not any(p.sealed for p in b.rows.values())
    own = b.rows[os.getpid()]
    assert own.ppid == os.getppid()
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        assert own.pgid == os.getpgrp()
    elif sys.platform == "win32":
        assert own.pgid is None
        assert own.threads is not None and own.threads > 0
    if sys.platform == "darwin":
        assert own.uid == os.geteuid() and own.kind in {"Apple", "Intel"}
        assert own.idle_wakeups is not None
        assert own.disk_written_bytes is not None and own.disk_read_bytes is not None
        assert own.gpu_percent is None and own.gpu_time_ns is None


def test_changed_rows_reconstruct_the_full_inventory() -> None:
    from gadren.model import difference, reduce_batch

    sampler = Sampler()
    previous = None
    for _ in range(5):
        snapshot = sampler.sample()
        reduced = reduce_batch(
            previous, difference(previous, snapshot, sampler.touched)
        )
        assert reduced == snapshot
        previous = snapshot
        time.sleep(0.025)
