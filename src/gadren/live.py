"""One live Gyldan query shared by the active tool bindings."""

from __future__ import annotations

import asyncio
import threading
import time
from contextlib import aclosing
from typing import TYPE_CHECKING

from .store import Reader, View
from .timeline import Timeline

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from ._types import LiveUpdate


class Live:
    def __init__(self, root: Path, name: str) -> None:
        self.root = root
        self.name = name
        self.lock = threading.Lock()
        self.callbacks: set[Callable[[LiveUpdate], None]] = set()
        self.latest: LiveUpdate | None = None
        self.timeline = Timeline(root, self._refresh)
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.task: asyncio.Task[None] | None = None

    def subscribe(
        self,
        callback: Callable[[LiveUpdate], None],
        *,
        initial: LiveUpdate | None = None,
    ) -> None:
        with self.lock:
            self.callbacks.add(callback)
            if len(self.callbacks) == 1:
                self.thread = threading.Thread(target=self._worker, daemon=True)
                self.thread.start()
            if self.latest is not None and self.latest is not initial:
                callback(self.latest)

    def unsubscribe(self, callback: Callable[[LiveUpdate], None]) -> None:
        with self.lock:
            self.callbacks.discard(callback)
            if self.callbacks:
                return
            if self.loop and self.task and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.task.cancel)
            thread = self.thread
        if thread:
            thread.join(timeout=3)
        with self.lock:
            self.latest = None
            self.timeline.close()

    def _refresh(self) -> None:
        with self.lock:
            if self.latest is not None:
                for callback in self.callbacks:
                    callback(self.latest)

    def _worker(self) -> None:
        try:
            asyncio.run(self._run())
        except asyncio.CancelledError:
            pass

    def _post(self, view: LiveUpdate) -> None:
        with self.lock:
            if self.callbacks and isinstance(view, View):
                self.timeline.observe(view)
            self.latest = view
            for callback in self.callbacks:
                callback(view)

    async def _run(self) -> None:
        with self.lock:
            if not self.callbacks:
                return
            self.loop = asyncio.get_running_loop()
            self.task = asyncio.current_task()
        while True:
            try:
                with Reader(self.root, self.name, charts=True) as reader:
                    async with aclosing(reader.watch()) as stream:
                        pending = asyncio.create_task(anext(stream))
                        live = False
                        view = None
                        try:
                            while True:
                                done, _ = await asyncio.wait([pending], timeout=0.5)
                                if done:
                                    view = pending.result()
                                    self._post(view)
                                    live = view.live()
                                    pending = asyncio.create_task(anext(stream))
                                elif view is not None and (
                                    live != view.live()
                                    or (
                                        view.sample
                                        and view.machine.age
                                        and time.time()
                                        >= view.received + view.machine.age
                                    )
                                ):
                                    view = reader.read()
                                    self._post(view)
                                    live = view.live()
                        finally:
                            pending.cancel()
                            await asyncio.gather(pending, return_exceptions=True)
            except Exception as exc:  # noqa: BLE001 - recover across query provider failures
                self._post(f"Query unavailable ({type(exc).__name__}). Retrying…")
                await asyncio.sleep(1)
