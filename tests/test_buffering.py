"""Force backpressure at the recording and collector boundaries."""

from __future__ import annotations

import io
import sys
import threading
import time
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from gadren import feed, protocol
from gadren.model import Snapshot, difference
from gadren.store import Machine

if TYPE_CHECKING:
    from pathlib import Path

    from pytest import CaptureFixture, MonkeyPatch


class Probe:
    native = None
    key = b""
    epoch = "test"
    boot = "boot"
    touched = None

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.clocks: list[int] = []
        self.full = threading.Event()
        self.extra = threading.Event()

    def sample(self, network: object) -> Snapshot:
        seq = len(self.clocks)
        if seq == self.capacity + 3:
            raise OSError("collector stopped")
        self.clocks.append(time.monotonic_ns())
        if seq == self.capacity:
            self.full.set()
        if seq > self.capacity:
            self.extra.set()
        return Snapshot(self.epoch, seq, self.clocks[-1], 0, 10, 2, {}, wall=seq + 1)

    def block(self) -> None:
        assert self.full.wait(5)
        assert not self.extra.wait(0.55)
        assert len(self.clocks) == self.capacity + 1


@pytest.mark.parametrize("capacity", [1, 3])
@pytest.mark.parametrize("remote", [False, True])
def test_backpressure(monkeypatch: MonkeyPatch, capacity: int, remote: bool) -> None:
    probe = Probe(capacity)
    monkeypatch.setattr(feed, "Sampler", lambda key: probe)
    if remote:
        start = io.BytesIO()
        protocol.start(start, b"", 250, capacity)
        start.seek(0)

        class Sink(io.BytesIO):
            flushes = 0

            def flush(self) -> None:
                self.flushes += 1
                if self.flushes == 2:  # Hello is first
                    probe.block()

        out = Sink()
        with pytest.raises(OSError, match="collector stopped"):
            feed.serve(start, out)
        out.seek(0)
        protocol.read_hello(out, 250)
        batches = [protocol.receive(out) for _ in range(capacity + 3)]
    else:
        machine = Machine(interval_ms=250, buffer_samples=capacity)
        with closing(feed._local(machine, b"", threading.Event())) as stream:
            batches = [next(stream)[0]]
            probe.block()
            resumed = time.time()
            for i in range(capacity + 2):
                batch, _, _, received = next(stream)
                if i < capacity:
                    assert received < resumed
                batches.append(batch)
            with pytest.raises(OSError, match="collector stopped"):
                next(stream)
    assert [(b.seq, b.base, b.clock, b.wall) for b in batches] == [
        (i, i - 1, clock, i + 1) for i, clock in enumerate(probe.clocks)
    ]
    assert probe.clocks[-1] - probe.clocks[-2] >= 240_000_000


def test_close_full_buffer(monkeypatch: MonkeyPatch) -> None:
    probe = Probe(1)
    monkeypatch.setattr(feed, "Sampler", lambda key: probe)
    with closing(
        feed._local(Machine(interval_ms=250, buffer_samples=1), b"", threading.Event())
    ) as stream:
        next(stream)
        probe.block()
    assert not probe.extra.is_set()
    assert not any(t.name == "gadren-capture" for t in threading.enumerate())


def test_delayed_remote(monkeypatch: MonkeyPatch) -> None:
    shim = """
import sys, time
from gadren import protocol
from gadren.model import Snapshot, difference
cfg = protocol.read_start(sys.stdin.buffer)
assert cfg["buffer_samples"] == 4
out = sys.stdout.buffer
protocol.hello(out, 'test', 'boot', '0.1.0', 250, 'test')
previous = None
for i in range(8):
    if i == 1:
        time.sleep(1.1)
    current = Snapshot('test', i, 1 + 250000000*i, 0, 10, 2, {})
    protocol.send(out, difference(previous, current))
    previous = current
"""
    monkeypatch.setattr(feed, "ssh", lambda *_: [sys.executable, "-c", shim])
    machine = Machine(host="fixture", interval_ms=250, buffer_samples=4)
    with closing(feed._remote(machine, b"", threading.Event())) as stream:
        assert next(stream)[0].seq == 0
        assert next(stream)[0].seq == 1
        time.sleep(2)  # storage blocked longer than the network silence budget
        assert [next(stream)[0].seq for _ in range(6)] == list(range(2, 8))
        with pytest.raises(ConnectionError):
            next(stream)


@pytest.mark.parametrize("capacity", [0, 257])
def test_invalid_capacity(capacity: int) -> None:
    with pytest.raises(ValueError):
        Machine(buffer_samples=capacity)
    request = io.BytesIO()
    protocol.start(request, b"", 250, capacity)
    request.seek(0)
    with pytest.raises(ValueError):
        protocol.read_start(request)


def test_silent_remote_times_out(monkeypatch: MonkeyPatch) -> None:
    shim = """
import sys, time
from gadren import protocol
from gadren.model import Snapshot, difference
protocol.read_start(sys.stdin.buffer)
out = sys.stdout.buffer
protocol.hello(out, 'test', 'boot', '0.1.0', 250, 'test')
protocol.send(out, difference(None, Snapshot('test', 0, 1, 0, 10, 2, {})))
time.sleep(10)
"""
    monkeypatch.setattr(feed, "ssh", lambda *_: [sys.executable, "-c", shim])
    machine = Machine(host="fixture", interval_ms=250, buffer_samples=1)
    with closing(feed._remote(machine, b"", threading.Event())) as stream:
        assert next(stream)[0].seq == 0
        with pytest.raises(TimeoutError):
            next(stream)


def test_legacy_start_defaults() -> None:
    request = io.BytesIO()
    protocol._push(request, "Start", {"version": 2, "key": b"", "interval_ms": 250})
    request.seek(0)
    assert protocol.read_start(request)["buffer_samples"] == 8


def test_remote_backlog_cannot_refresh_live_status(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from gadren import recorder
    from gadren.store import Reader, Recorder

    clock = Mock(wraps=time)
    monkeypatch.setattr(recorder, "time", clock)
    machine = Machine(host="fixture", interval_ms=250, buffer_samples=4)
    with Recorder(tmp_path, machine) as writer:
        previous = None
        # Ten frames at one-second arrivals while the source advances by
        # 250 ms per frame, followed by FIFO drain and timely progress.
        with Reader(tmp_path, writer.name) as reader:
            for seq in range(42):
                elapsed = max(min(seq, 10) * 1000, seq * 250)
                clock.monotonic_ns.return_value = (elapsed + 1000) * 1_000_000
                received = 1000 + elapsed / 1000
                sample = Snapshot("one", seq, 1 + seq * 250_000_000, 0, 10, 2, {})
                batch = difference(previous, sample)
                writer.append(batch, "boot", received)
                if seq in (0, 1, 2, 10, 36, 37, 41):
                    if seq == 10:
                        writer.append(batch, "boot", received)
                    view = reader.read()
                    assert view.sample == sample and view.received == received
                    assert view.live(received) == (seq <= 1 or seq >= 37)
                    assert not view.gaps
                previous = sample
            # A new source clock must not inherit the old offset.
            writer.mark("gap")
            writer.append(
                difference(None, Snapshot("two", 0, 1, 0, 10, 2, {})), "boot", 1011
            )
            assert reader.read().live(1011)


def test_buffer_help(monkeypatch: MonkeyPatch, capsys: CaptureFixture[str]) -> None:
    from gadren import cli

    monkeypatch.setattr(sys, "argv", ["gadren", "collect", "--help"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "desktop/monitor" in help_text
    assert "negotiates this limit with collect" in help_text
