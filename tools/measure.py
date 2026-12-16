"""Local qualification probe. No real protected details or credential-store access."""

import argparse
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from nacl.public import PrivateKey

from gadren.collector import Sampler
from gadren.feed import Monitor
from gadren.protection import Keys
from gadren.store import Machine, Reader, usage


def synthetic(key):
    def details(pid, birth):
        return {
            "arguments": ["example", str(pid)],
            "environment": {"TEST": "x" * 256},
            "path": "sample",
        }

    return Sampler(key, details=details)


def measure(root, seconds, backend):
    m = Monitor(root, Machine())
    start = time.monotonic()
    cpu = time.process_time()
    stamps = []
    delivered = []

    def tick():
        stamps.append((time.monotonic(), time.process_time()))
        if backend:
            delivered.append(source.latest.sample.seq)

    try:
        name = m.start()
        if backend:
            from pyrolyze import active_runtime_mode

            from gadren.desktop import mounted
            from gadren.panels import _state

            print("active_runtime_mode", active_runtime_mode(), flush=True)

            if backend == "qt6":
                os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            with mounted(root, name, backend) as (desk, native, source):
                timers = [threading.Timer(t, tick) for t in (4, 4 + seconds)]
                for timer in timers:
                    timer.start()
                desk.host.module.run(native, desk.host, 5 + seconds)
                for timer in timers:
                    timer.join()
                assert not desk.errors
                state = _state(next(iter(desk.sessions.values())))
                print(
                    "Live query sequences",
                    delivered,
                    "last GRIP sequence",
                    state.latest.sample.seq,
                )
                assert delivered[1] - delivered[0] >= seconds - 1
                assert state.latest.sample.seq >= delivered[1] - 1
        else:
            time.sleep(4)
            tick()
            time.sleep(seconds)
            tick()
        with Reader(root, name) as reader:
            v = reader.read()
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
    parser.add_argument("--backend", choices=["qt6", "tk", "appkit"])
    args = parser.parse_args()
    public = bytes(PrivateKey.generate().public_key)
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(Keys, "public", lambda self: public),
        patch("gadren.feed.Sampler", synthetic),
    ):
        measure(Path(tmp), args.seconds, args.backend)
