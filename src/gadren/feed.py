"""One sampling worker per Gryth tab, with at most one pending UI delivery."""

import re
from collections.abc import Callable
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from threading import Event, Lock, Thread

from .collector import Snapshot, samples
from .protocol import read_snapshot


def destination(value: str) -> str:
    if not re.fullmatch(r"(?:[\w.][\w.-]*@)?[\w][\w.-]*", value, flags=re.ASCII):
        raise ValueError("Use an SSH host alias or [user@]hostname")
    return value


def ssh_command(host: str, interval: float) -> list[str]:
    return [
        "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=10", "--", destination(host),
        "gadren", "collect", "--interval", str(float(interval)),
    ]


def _terminate(process: Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except TimeoutExpired:
            process.kill()
            process.wait()


class Feed:
    def __init__(self, host: str | None, interval: float, deliver: Callable):
        self.host = host
        self.interval = interval
        self.deliver = deliver
        self.stop = Event()
        self.child: Popen | None = None
        self.lock = Lock()
        self.pending: Snapshot | str | None = None
        self.thread = Thread(target=self._run, name="gadren-feed", daemon=True)

    def close(self):
        self.stop.set()
        if self.child is not None:
            _terminate(self.child)
        self.thread.join(timeout=2)

    def take(self) -> Snapshot | str | None:
        with self.lock:
            result, self.pending = self.pending, None
            return result

    def _post(self, value: Snapshot | str):
        with self.lock:
            notify = self.pending is None
            self.pending = value
        if notify:
            self.deliver()

    def _run(self):
        try:
            if self.host is None:
                for sample in samples(self.interval, self.stop):
                    self._post(sample)
            else:
                self._remote(self.host)
        except Exception as exc:
            if not self.stop.is_set():
                self._post(f"{self.host or 'Local collector'} · {exc}")

    def _remote(self, host: str):
        # Inherit stderr for SSH diagnostics. Only stdout carries TAUT.
        with Popen(ssh_command(host, self.interval), stdin=DEVNULL, stdout=PIPE) as child:
            self.child = child
            try:
                while not self.stop.is_set():
                    sample = read_snapshot(child.stdout)
                    if sample is None:
                        code = child.wait(timeout=2)
                        raise ConnectionError(
                            f"SSH stream ended (exit {code}). Check authentication "
                            "and the remote gadren command, then reopen this tool."
                        )
                    self._post(sample)
            finally:
                _terminate(child)
