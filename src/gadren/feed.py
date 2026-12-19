"""Monitor-owned capture, independent of panels and viewer lifetime."""

from __future__ import annotations

import queue
import random
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import closing, nullcontext
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING

import msgspec

from . import protocol
from .collector import Sampler
from .model import difference
from .protection import Keys, key_id
from .remote import check_source, launcher, ssh
from .store import Machine, Recorder

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator
    from threading import Event
    from typing import BinaryIO

    from ._types import Delivery, Fields, NetworkSample
    from .model import Batch


def capture(
    sampler: Sampler, interval_ms: int, stop: Event
) -> Generator[Batch, None, None]:
    if sys.platform == "darwin":
        from .darwin_network import counters

        source = counters(interval_ms)
    else:
        source = nullcontext(None)
    with source as network:
        yield from _samples(sampler, interval_ms, stop, network)


def _samples(
    sampler: Sampler,
    interval_ms: int,
    stop: Event,
    network: Callable[[], NetworkSample] | None,
) -> Iterator[Batch]:
    previous = None
    period = interval_ms / 1000
    while not stop.is_set():
        # The first network report can block. Anchor the next tick at
        # inventory capture, after both that read and any queue wait.
        traffic = network() if network else None
        deadline = time.monotonic() + period
        if sampler.native is not None and not sampler.key:
            yield sampler.native_batch()
        else:
            current = sampler.sample(traffic)
            yield difference(previous, current, sampler.touched)
            previous = current
        if stop.wait(max(0, deadline - time.monotonic())):
            return


def _buffered(
    sampler: Sampler, interval: int, capacity: int, stop: Event
) -> Generator[tuple[Batch, float], None, None]:
    """Reserve space before advancing capture. Writes never hold the queue lock."""
    pending: deque[tuple[Batch, float]] = deque()
    changed = threading.Condition()
    closed = threading.Event()
    failure: BaseException | None = None
    finished = False

    def produce() -> None:
        nonlocal failure, finished
        try:
            with closing(capture(sampler, interval, closed)) as samples:
                while not stop.is_set():
                    with changed:
                        changed.wait_for(
                            lambda: closed.is_set() or len(pending) < capacity
                        )
                        if closed.is_set():
                            return
                    batch = next(samples, None)
                    if batch is None:
                        return
                    with changed:
                        pending.append((batch, time.time()))
                        changed.notify()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the writer thread
            failure = exc
        finally:
            with changed:
                finished = True
                changed.notify()

    thread = threading.Thread(target=produce, name="gadren-capture")
    thread.start()
    try:
        while not stop.is_set():
            with changed:
                if not pending:
                    if finished:
                        if failure:
                            raise failure
                        return
                    changed.wait(timeout=0.1)
                    continue
                item = pending.popleft()
                changed.notify()
            yield item
    finally:
        with changed:
            closed.set()
            changed.notify()
        thread.join()


def serve(source: BinaryIO, out: BinaryIO) -> None:
    start = protocol.read_start(source)
    sampler = Sampler(start["key"])
    interval = start["interval_ms"]
    protocol.hello(
        out, sampler.epoch, sampler.boot, version("gadren"), interval, sys.platform
    )
    features = ("cpu_per_core", "process_counters", "process_relations", "system_io")
    if (
        sampler.native is not None
        and not sampler.key
        and out is getattr(sys.stdout, "buffer", None)
        and all(start[k] for k in features)
    ):
        from . import _capture

        # After negotiation the native collector owns the binary stdout pipe.
        _capture.stream(sampler.native, interval, start["buffer_samples"])
        return
    with closing(
        _buffered(sampler, interval, start["buffer_samples"], threading.Event())
    ) as batches:
        for batch, _ in batches:
            protocol.send(
                out,
                batch,
                cores=bool(start["cpu_per_core"]),
                extended=bool(start["process_counters"]),
                relations=bool(start["process_relations"]),
                system_io=bool(start["system_io"]),
            )


class _LaunchFailure(ConnectionError):
    """Only locally defined messages may appear in recording status."""


def _remote(
    machine: Machine, key: bytes, stop: Event
) -> Generator[Delivery, None, None]:
    cmdline = ssh(machine.host, launcher(machine.environment, machine.collector_path))
    grace = (machine.buffer_samples + 3) * machine.interval_ms / 1000
    events: queue.Queue[tuple[Batch | Fields | Exception, float]] = queue.Queue(
        maxsize=machine.buffer_samples
    )
    closed = threading.Event()

    def put(item: Batch | Fields | Exception) -> None:
        stamped = item, time.time()
        while not closed.is_set():
            try:
                events.put(stamped, timeout=0.1)
                return
            except queue.Full:
                continue

    with subprocess.Popen(
        cmdline,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:

        def pump() -> None:
            try:
                assert child.stdin is not None and child.stdout is not None
                protocol.start(
                    child.stdin, key, machine.interval_ms, machine.buffer_samples
                )
                child.stdin.close()
                header = protocol.read_hello(child.stdout, machine.interval_ms)
                put(header)
                while not closed.is_set():
                    # The sole reader must not pull an extra batch off the pipe.
                    if events.full():
                        closed.wait(0.01)
                        continue
                    put(protocol.receive(child.stdout, assembly_timeout=max(10, grace)))
            except (OSError, ValueError, EOFError):
                put(ConnectionError("SSH or TAUT failure"))

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            deadline = time.monotonic() + 15
            header = None
            first = True
            while not stop.is_set():
                try:
                    item, received = events.get(timeout=0.1)
                except queue.Empty:
                    if time.monotonic() > deadline:
                        raise TimeoutError
                    continue
                if isinstance(item, Exception):
                    if header is None:
                        # Don't copy any remote output into logs or the catalog.
                        try:
                            code = child.wait(timeout=0.2)
                        except subprocess.TimeoutExpired:
                            code = None
                        if code == 255:
                            raise _LaunchFailure(
                                "SSH failed · check access and host key"
                            )
                        if code in (126, 127) and not machine.environment:
                            raise _LaunchFailure(
                                "Cannot start Gadren · check collector path"
                            )
                        raise _LaunchFailure("Collector handshake failed")
                    raise item
                if header is None:
                    assert isinstance(item, dict)
                    header = item
                    deadline = time.monotonic() + max(15, grace)
                    continue
                assert not isinstance(item, dict)
                if first and item.base != -1:
                    raise ValueError("missing initial inventory")
                if not first and item.base == -1 and item.seq != 0:
                    raise ValueError("invalid initial sequence")
                if item.epoch != header["epoch"]:
                    raise ValueError("unexpected epoch")
                first = False
                yield item, header["boot"], header["build"], received
                # Only silence while waiting counts. Remote clock offsets vary
                # as a FIFO drains and local storage may itself block indefinitely.
                deadline = time.monotonic() + grace
        finally:
            closed.set()
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            reader.join(timeout=2)


def _local(
    machine: Machine, key: bytes, stop: Event
) -> Generator[Delivery, None, None]:
    # Local capture stays in-process to avoid duplicating serialisation work.
    sampler = Sampler(key)
    build = version("gadren")
    with closing(
        _buffered(sampler, machine.interval_ms, machine.buffer_samples, stop)
    ) as batches:
        for batch, received in batches:
            yield batch, sampler.boot, build, received


class Monitor:
    def __init__(self, root: Path, machine: Machine, count: int = 0) -> None:
        check_source(machine.host, machine.environment, machine.collector_path)
        self.root = root
        self.machine = machine
        self.stop = threading.Event()
        self.count = count
        self.retry_status: str | None = None
        self.error: str | None = None
        self.ready = threading.Event()
        self.name: str | None = None
        self.thread = threading.Thread(target=self.run, name="gadren-monitor")

    def start(self) -> str:
        self.thread.start()
        self.ready.wait()
        if not self.name:
            raise RuntimeError(self.error)
        return self.name

    def close(self) -> None:
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join()

    def run(self) -> None:
        try:
            with Recorder(self.root, self.machine) as writer:
                self.name = writer.name
                self.ready.set()
                key = b""
                if not self.machine.metrics_only:
                    try:
                        key = Keys(self.root).public()
                    except Exception:  # noqa: BLE001 - credential backends fail closed
                        print(
                            "OS credential store unavailable. Recording metrics only.",
                            file=sys.stderr,
                        )
                        self.machine = msgspec.structs.replace(
                            self.machine, metrics_only=True
                        )
                        writer.configure(self.machine)
                self._record(writer, key)
        except Exception as exc:  # noqa: BLE001 - report only exception type across monitor boundary
            self.error = f"Monitor stopped ({type(exc).__name__})"
        finally:
            self.ready.set()

    def _record(self, writer: Recorder, key: bytes) -> None:
        source = _remote if self.machine.host else _local
        delay = 1
        written = 0
        while not self.stop.is_set():
            try:
                with closing(source(self.machine, key, self.stop)) as batches:
                    for batch, boot, build, received in batches:
                        if self.stop.is_set():
                            break
                        if writer.machine.version != build:
                            writer.configure(
                                msgspec.structs.replace(writer.machine, version=build)
                            )
                        blobs = [r.sealed for r in batch.adds if r.sealed]
                        blobs.extend(
                            c.values["sealed"]
                            for c in batch.changes
                            if c.values.get("sealed")
                        )
                        if blobs and (
                            not key or any(not b.startswith(key_id(key)) for b in blobs)
                        ):
                            raise ValueError("unexpected metadata envelope")
                        if batch == writer.last and writer.continuous:
                            continue
                        writer.append(batch, boot, received)
                        self.retry_status = None
                        written += 1
                        if batch.seq >= 1:
                            delay = 1
                        if self.count and written >= self.count:
                            return
            except (OSError, ValueError, EOFError) as exc:
                if self.stop.is_set():
                    break
                reason = (
                    str(exc) if isinstance(exc, _LaunchFailure) else type(exc).__name__
                )
                writer.mark(f"gap · {reason} · retry in {delay}s")
                self.retry_status = writer.state.status
                print(
                    self.machine.host or "local", writer.state.status, file=sys.stderr
                )
                self.stop.wait(delay * random.uniform(0.85, 1))
                delay = min(60, delay * 2)
