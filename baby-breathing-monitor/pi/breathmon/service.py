"""Runs the sensor, the estimator and the monitor, and publishes results.

The sensor and the number crunching run in a background thread so the web
server stays responsive. Results are handed to the asyncio side through a
``Hub`` that keeps the latest status, recent waveform and events, and fans
updates out to connected clients.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from .config import Config
from .monitor import Monitor, Status
from .processing import BreathingEstimator
from .sources import Source

log = logging.getLogger(__name__)


class Hub:
    """Latest state plus a set of subscriber queues. Lives on the event loop."""

    def __init__(self, history_s: float, waveform_hz: float):
        self.status: Status | None = None
        self.waveform: deque[tuple[float, float]] = deque(maxlen=int(history_s * waveform_hz) + 1)
        self.events: deque[dict] = deque(maxlen=500)
        self._subs: set[asyncio.Queue] = set()
        self.last_update_wall: float | None = None

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "status": self._status_dict(),
            "waveform": [[round(t, 2), round(v, 4)] for t, v in self.waveform],
            "events": list(self.events),
        }

    def publish(self, status: Status, wall: float, samples: list[tuple[float, float]], events: list[dict]) -> None:
        self.status = status
        self.last_update_wall = wall
        self.waveform.extend(samples)
        self.events.extend(events)
        msg = {
            "type": "update",
            "status": self._status_dict(),
            "samples": [[round(t, 2), round(v, 4)] for t, v in samples],
            "events": events,
        }
        for q in list(self._subs):
            if q.full():
                # A slow client: drop its oldest message rather than block.
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    def _status_dict(self) -> dict | None:
        if self.status is None:
            return None
        return self.status.to_dict()


class MonitorService:
    def __init__(self, cfg: Config, source_factory: Callable[[], Source], hub: Hub):
        self.cfg = cfg
        self.source_factory = source_factory
        self.hub = hub
        self.monitor = Monitor(cfg.monitor)
        self.source: Source | None = None
        self.source_name = "not started"
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._watchdog: asyncio.Task | None = None
        self._last_frame_mono = time.monotonic()
        self._fault_reason: str | None = None
        self._n_events = 0
        self._lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._last_frame_mono = time.monotonic()
        self._thread = threading.Thread(target=self._run, name="sensor", daemon=True)
        self._thread.start()
        self._watchdog = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        self._stopping.set()
        if self.source:
            self.source.stop()
        if self._watchdog:
            self._watchdog.cancel()
        if self._thread:
            await asyncio.to_thread(self._thread.join, 5)

    # -- sensor thread -------------------------------------------------------
    def _run(self) -> None:
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                self.source = self.source_factory()
                self.source_name = self.source.describe()
                log.info("Sensor source: %s", self.source_name)
                self._consume(self.source)
                if self._stopping.is_set():
                    break
                self._fault("sensor stream ended")
            except Exception as exc:  # keep running whatever the sensor does
                log.exception("Sensor error")
                self._fault(str(exc) or type(exc).__name__)
            self._stopping.wait(backoff)
            backoff = min(backoff * 2, 30.0)

    def _consume(self, source: Source) -> None:
        est = BreathingEstimator(self.cfg.processing, source.update_rate_hz, self.cfg.monitor.amplitude_window_s)
        offset: float | None = None
        for frame in source.frames():
            if self._stopping.is_set():
                return
            self._last_frame_mono = time.monotonic()
            if offset is None:
                offset = time.time() - frame.t
            e = est.push(frame.sweep, frame.t)
            if e is None:
                continue
            # Everything downstream works in wall-clock seconds.
            e = replace(e, t=e.t + offset)
            samples = [(t + offset, v) for t, v in est.waveform]
            est.waveform.clear()
            with self._lock:
                self._fault_reason = None
                status = self.monitor.update(e)
                events = self._new_events()
            self._post(status, e.t, samples, events)

    # -- helpers -------------------------------------------------------------
    def _fault(self, reason: str) -> None:
        with self._lock:
            self._fault_reason = reason
            status = self.monitor.sensor_fault(time.time(), reason)
            events = self._new_events()
        self._post(status, status.t, [], events)

    def _new_events(self) -> list[dict]:
        total = self.monitor.total_events
        n = min(total - self._n_events, len(self.monitor.events))
        self._n_events = total
        return [ev.to_dict() for ev in list(self.monitor.events)[len(self.monitor.events) - n :]] if n else []

    def _post(self, status: Status, wall: float, samples, events) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self.hub.publish, status, wall, samples, events)

    async def _watch(self) -> None:
        timeout = self.cfg.monitor.sensor_timeout_s
        while True:
            await asyncio.sleep(0.5)
            silent = time.monotonic() - self._last_frame_mono
            if silent > timeout and self._fault_reason is None:
                await asyncio.to_thread(self._fault, f"no data for {silent:.0f} s")
