"""Real A111 sensor, read through Acconeer's exploration server.

Acconeer's A111 driver is a closed-source library that only runs on ARM
(the Raspberry Pi here). Their Raspberry Pi SDK ships an "exploration server"
that drives the sensor over SPI and streams data on a local socket
(port 6110). This source connects to that server with Acconeer's Python
client (``pip install 'breathmon[acconeer]'``). See docs/pi-setup.md.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator

import numpy as np

from ..config import SensorConfig
from .base import Frame, Source

log = logging.getLogger(__name__)


class AcconeerSource(Source):
    def __init__(self, sensor: SensorConfig):
        try:
            import acconeer.exptool as et  # noqa: F401
        except ImportError as exc:  # pragma: no cover - depends on the Pi setup
            raise RuntimeError(
                "Acconeer's Python client is not installed. Run: pip install 'breathmon[acconeer]'"
            ) from exc
        self.sensor = sensor
        self.update_rate_hz = float(sensor.update_rate_hz)
        self._stop = threading.Event()

    def describe(self) -> str:
        s = self.sensor
        return f"Acconeer A111 via {s.host}, {s.range_start_m:.2f}-{s.range_end_m:.2f} m @ {s.update_rate_hz:g} Hz"

    def stop(self) -> None:
        self._stop.set()

    def frames(self) -> Iterator[Frame]:  # pragma: no cover - needs hardware
        import acconeer.exptool as et

        client = et.a111.Client(host=self.sensor.host)
        config = et.a111.IQServiceConfig()
        config.range_interval = [self.sensor.range_start_m, self.sensor.range_end_m]
        config.update_rate = self.sensor.update_rate_hz
        config.gain = self.sensor.gain

        info = client.connect()
        log.info("Connected to A111 server: %s", info.get("version_str", "unknown version"))
        session = client.setup_session(config)
        log.info("Session: %s", session)
        client.start_session()
        try:
            while not self._stop.is_set():
                _, data = client.get_next()
                yield Frame(time.monotonic(), np.asarray(data, dtype=np.complex128))
        finally:
            try:
                client.stop_session()
            finally:
                client.disconnect()
