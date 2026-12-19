"""Measure the installed metrics-only producer over its regular TAUT pipe."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time

import psutil

from gadren import protocol
from gadren.model import reduce_batch


def cpu_seconds(process: psutil.Process) -> float:
    # Windows virtual environments can launch the interpreter via a redirector.
    # The redirector stays alive while its child does all the work.
    seconds = 0.0
    for participant in [process, *process.children(recursive=True)]:
        times = participant.cpu_times()
        seconds += times.user + times.system
    return seconds


def measure(seconds: int) -> None:
    interval_ms = 1000
    warmup = 3
    if seconds < 1:
        raise ValueError("measurement must include at least one interval")
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "gadren.cli",
            "collect",
            "--protocol",
            str(protocol.VERSION),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdin and child.stdout
            process = psutil.Process(child.pid)
            protocol.start(child.stdin, b"", interval_ms)
            child.stdin.close()
            header = protocol.read_hello(child.stdout, interval_ms)
            view = None
            for seq in range(warmup + seconds + 1):
                batch = protocol.receive(child.stdout)
                if batch.seq != seq or batch.epoch != header["epoch"]:
                    raise ValueError("unexpected sample sequence")
                view = reduce_batch(view, batch)
                if seq == warmup:
                    started = time.monotonic()
                    baseline = cpu_seconds(process)
            elapsed = time.monotonic() - started
            consumed = cpu_seconds(process) - baseline
            if consumed <= 0:
                raise RuntimeError("no measurable collector CPU time, try a longer run")
            percent = 100 * consumed / elapsed
            assert view is not None
            print(f"{len(view.rows)} processes, {seconds} intervals in {elapsed:.2f}s")
            print(
                f"Collector only {percent:.3f}% of one core, excluding SSH and storage"
            )
        finally:
            if child.stdout:
                child.stdout.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    measure(parser.parse_args().seconds)
