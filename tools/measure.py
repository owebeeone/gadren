"""Local qualification probe. No real protected details or credential-store access."""

from __future__ import annotations

import argparse
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from nacl.public import PrivateKey

from gadren.collector import Sampler
from gadren.feed import Monitor
from gadren.protection import Keys
from gadren.store import Machine, Reader, View, usage

if TYPE_CHECKING:
    from gadren._types import ProcessDetails


def synthetic(key: bytes) -> Sampler:
    def details(pid: int, birth: int) -> ProcessDetails:
        return {
            "arguments": ["example", str(pid)],
            "environment": {"TEST": "x" * 256},
            "path": "sample",
        }

    return Sampler(key, details=details)


def measure(root: Path, seconds: float, backend: str | None) -> None:
    m = Monitor(root, Machine())
    start = time.monotonic()
    cpu = time.process_time()
    stamps = []
    delivered: list[int] = []

    def tick() -> None:
        stamps.append((time.monotonic(), time.process_time()))
        if backend:
            latest = source.latest
            assert isinstance(latest, View) and latest.sample is not None
            delivered.append(latest.sample.seq)

    try:
        name = m.start()
        if backend:
            from pyrolyze import active_runtime_mode

            from gadren.desktop import mounted
            from gadren.panels import _state

            print("active_runtime_mode", active_runtime_mode(), flush=True)

            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            with mounted(root, name) as (desk, native, source):
                timers = [threading.Timer(t, tick) for t in (4, 4 + seconds)]
                for timer in timers:
                    timer.start()
                desk.host.module.run(native, desk.host, 5 + seconds)
                for timer in timers:
                    timer.join()
                assert not desk.errors
                state = _state(next(iter(desk.sessions.values())))
                last = state.latest
                assert isinstance(last, View) and last.sample is not None
                print(
                    "Live query sequences",
                    delivered,
                    "last GRIP sequence",
                    last.sample.seq,
                )
                assert delivered[1] - delivered[0] >= seconds - 1
                assert last.sample.seq >= delivered[1] - 1
        else:
            time.sleep(4)
            tick()
            time.sleep(seconds)
            tick()
        with Reader(root, name) as reader:
            v = reader.read()
            assert v.sample is not None
            print(
                "Processes",
                len(v.sample.rows),
                "last committed sequence",
                v.sample.seq,
                "gaps",
                v.gaps,
                "status",
                v.status,
            )
            assert v.live() and not v.gaps and v.sample.seq >= seconds + 2
    finally:
        m.close()
    (a, p), (b, q) = stamps
    print(f"First {a - start:.2f}s consumed {p - cpu:.3f}s of CPU")
    pct = 100 * (q - p) / (b - a)
    print(
        f"{backend or 'headless'} over {b - a:.2f}s used {pct:.3f}% of one core. "
        f"Budget {'PASS' if pct < (5 if backend else 1) else 'FAIL'}",
        flush=True,
    )
    print(usage(root, name), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--backend", choices=["qt6"])
    args = parser.parse_args()
    public = bytes(PrivateKey.generate().public_key)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(Keys, "public", lambda self: public),
        patch("gadren.feed.Sampler", synthetic),
    ):
        measure(Path(tmp), args.seconds, args.backend)
