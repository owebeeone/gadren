"""Process counter availability, identity and namespace isolation."""

from __future__ import annotations

import io
from datetime import datetime
from typing import TYPE_CHECKING

import pytest

from gadren.darwin_network import _parse, merge
from gadren.model import NamespaceTraffic, Row, Snapshot, difference, reduce_batch
from gadren.protocol import receive, send
from gadren.store import Machine, Reader, Recorder

if TYPE_CHECKING:
    from pathlib import Path


def test_macos_summary_pid_reuse_and_unavailable() -> None:
    now = datetime(2026, 12, 16, 0, 0, 0, 100000).timestamp()
    summary = _parse(
        b"time,,bytes_in,packets_out,packets_in,bytes_out,\r\n"
        b"23:59:59.950000,some.app,worker.7,1000,5,10,0,\r\n"
        b"23:59:59.951000,ended.8,10,1,1,10,\r\n",
        now,
    )
    rows = {
        7: Row(7, int((now - 1) * 1e6), "worker"),
        8: Row(8, int(now * 1e6), "replacement"),
    }
    touched: set[int] = set()
    previous = merge(rows, set(), touched, summary)
    assert previous == touched == {7}
    assert rows[7].network_bytes_received == 1000
    assert rows[7].network_packets_received == 10
    assert rows[7].network_bytes_sent == 0 and rows[7].network_packets_sent == 5
    assert rows[8].network_bytes_sent is None
    assert not merge(rows, previous, touched, (0, {}))
    assert rows[7].network_bytes_sent is None


def test_stream_shared_traffic_and_history(tmp_path: Path) -> None:
    previous = None
    samples = []
    with Recorder(tmp_path, Machine(bucket=10)) as writer:
        for seq, stamp in enumerate((100, 101, 102, 110)):
            rows = {
                7: Row(
                    7,
                    1,
                    "a",
                    uid=0,
                    username="root",
                    ppid=(0, 1, None, 1)[seq],
                    pgid=(7, 7, 9, 9)[seq],
                    netns="12",
                    disk_written_bytes=seq,
                ),
                8: Row(8, 2, "b", netns="12" if seq < 2 else None),
            }
            stats = {"12": NamespaceTraffic(1024, 1, seq, seq)} if seq != 1 else {}
            current = Snapshot(
                "linux", seq, seq + 1, 30, 1024, 512, rows, namespaces=stats
            )
            buf = io.BytesIO()
            send(buf, difference(previous, current))
            writer.append(receive(io.BytesIO(buf.getvalue())), "boot", stamp)
            assert writer.data is not None
            [shared] = writer.data.records("NetworkNamespace")
            assert shared["properties"]["members"] == (2 if seq < 2 else 1)
            assert shared["properties"].get("sent_bytes") == (seq if stats else None)
            links = [
                r["properties"].get("network_namespace")
                for r in writer.data.records("Process")
            ]
            assert (
                links.count({"$ref": shared["id"]}) == shared["properties"]["members"]
            )
            assert all(
                "network_bytes_sent" not in r["properties"]
                for r in writer.data.records("ProcessMetrics")
            )
            previous = current
            samples.append(current)
    with Reader(tmp_path, writer.name) as reader:
        for offset, expected in enumerate(reversed(samples)):
            assert reader.read(offset).sample == expected


def test_extended_and_legacy_monitors() -> None:
    previous = None
    wire = io.BytesIO()
    for seq, value in enumerate((None, 0, 42, None)):
        row = Row(
            15,
            4,
            "test",
            uid=0,
            username="user",
            kind="Intel",
            ppid=value,
            pgid=value,
            idle_wakeups=value,
            disk_read_bytes=value,
            network_packets_received=value,
            gpu_time_ns=value,
            gpu_percent=float(value) if value is not None else None,
        )
        snap = Snapshot("e", seq, seq + 1, 0, 10, 5, {15: row})
        batch = difference(previous, snap)
        full = io.BytesIO()
        send(full, batch)
        assert reduce_batch(previous, receive(io.BytesIO(full.getvalue()))) == snap
        send(wire, batch, extended=False)
        previous = snap
    wire.seek(0)
    previous = None
    for _ in range(4):
        previous = reduce_batch(previous, receive(wire))
        assert previous.rows[15] == Row(15, 4, "test")
    with pytest.raises(ValueError):
        reduce_batch(
            None,
            difference(
                None,
                Snapshot(
                    "e",
                    0,
                    1,
                    0,
                    10,
                    5,
                    {},
                    namespaces={"12": NamespaceTraffic(1, 2, 3, 4)},
                ),
            ),
        )


def test_network_helper_exits_on_abrupt_collector_loss() -> None:
    import subprocess
    import sys

    import psutil

    if sys.platform != "darwin":
        pytest.skip("macOS network helper")
    script = """
import time
from gadren.darwin_network import counters
with counters(1000) as read:
    read()
    print("ready",flush=True)
    time.sleep(10)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stdout.readline().strip() == b"ready"
            helpers = psutil.Process(child.pid).children(recursive=True)
            assert any(p.name() == "nettop" for p in helpers)
        finally:
            child.kill()
            child.wait(timeout=3)
    _, remaining = psutil.wait_procs(helpers, timeout=3)
    for helper in remaining:
        if helper.is_running():
            helper.terminate()
    assert not remaining


def test_close_with_unread_network_report() -> None:
    import sys
    import time

    if sys.platform != "darwin":
        pytest.skip("macOS network helper")
    import psutil

    from gadren.darwin_network import counters

    before = set(psutil.Process().children(recursive=True))
    with counters(1000):
        # Leave the first report unread, like a slow consumer on exit.
        deadline = time.monotonic() + 2
        while True:
            children = set(psutil.Process().children(recursive=True)) - before
            workers = [child for child in children if child.name() == "nettop"]
            if workers or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        assert workers
        time.sleep(0.1)
    assert not psutil.wait_procs(workers, timeout=2)[1]


def test_process_rate_needs_continuous_source_clock_and_counter() -> None:
    from gadren.process_chart import rate

    field = "network_bytes_sent"
    prev = {"epoch": "a", "clock": 10**9, field: 10}
    current = {"epoch": "a", "clock": 15 * 10**8, field: 16}
    assert rate(prev, current, field) == 12
    assert rate(prev, dict(current, network_bytes_sent=10), field) == 0
    for change in ({"epoch": "b"}, {"clock": 0}, {field: None}, {field: 3}):
        assert rate(prev, current | change, field) is None
    assert rate(None, current, field) is None
