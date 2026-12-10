import asyncio
import threading

import pytest
from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from breathmon.__main__ import main
from breathmon.config import Config
from breathmon.server import create_app, is_loopback
from breathmon.service import Hub, MonitorService
from breathmon.sources import Frame, Scenario, Segment, SimulatedSource, Source


def make_client(cfg: Config, factory) -> TestClient:
    hub = Hub(cfg.server.history_s, cfg.processing.waveform_hz)
    app = create_app(cfg, MonitorService(cfg, factory, hub))
    return TestClient(TestServer(app))


def sim_factory(cfg):
    # Real-time pacing so the service behaves like it would with the sensor.
    return lambda: SimulatedSource(Scenario([Segment("breathing", 600)]), cfg.sensor, realtime=True)


async def test_health_status_and_websocket():
    cfg = Config()
    async with make_client(cfg, sim_factory(cfg)) as client:
        r = await client.get("/api/health")
        assert r.status == 200
        body = await r.json()
        assert body["source"].startswith("simulated")

        ws = await client.ws_connect("/ws")
        first = await ws.receive_json(timeout=5)
        assert first["type"] == "snapshot"
        upd = await ws.receive_json(timeout=5)
        assert upd["type"] == "update"
        assert upd["status"]["state"] in {"starting", "breathing"}
        assert isinstance(upd["samples"], list)
        await ws.close()

        r = await client.get("/api/status")
        assert (await r.json())["state"] in {"starting", "breathing"}
        r = await client.get("/")
        assert "text/html" in r.headers["Content-Type"]


async def test_token_required_when_configured():
    cfg = Config()
    cfg.server.token = "s3cret-token"
    async with make_client(cfg, sim_factory(cfg)) as client:
        assert (await client.get("/api/health")).status == 401
        assert (await client.get("/api/health?token=wrong")).status == 401
        assert (await client.get("/api/health?token=s3cret-token")).status == 200
        r = await client.get("/api/status", headers={"Authorization": "Bearer s3cret-token"})
        assert r.status == 200
        # The page itself holds no data and loads without the token.
        assert (await client.get("/")).status == 200
        with pytest.raises(WSServerHandshakeError):
            await client.ws_connect("/ws")
        ws = await client.ws_connect("/ws?token=s3cret-token")
        assert (await ws.receive_json(timeout=5))["type"] == "snapshot"
        await ws.close()


class StallingSource(Source):
    """Sends a few frames, then hangs like a dead sensor."""

    update_rate_hz = 60.0

    def __init__(self):
        self._stop = threading.Event()

    def frames(self):
        import numpy as np

        for i in range(30):
            yield Frame(i / 60, np.ones(100, dtype=complex))
        self._stop.wait()

    def stop(self):
        self._stop.set()


class CrashingSource(Source):
    update_rate_hz = 60.0

    def frames(self):
        raise OSError("SPI device not found")
        yield  # pragma: no cover


async def test_watchdog_reports_stalled_sensor():
    cfg = Config()
    cfg.monitor.sensor_timeout_s = 1.0
    async with make_client(cfg, StallingSource) as client:
        state = None
        for _ in range(50):
            st = await (await client.get("/api/status")).json()
            state = st and st["state"]
            if state == "sensor_fault":
                break
            await asyncio.sleep(0.1)
        assert state == "sensor_fault"
        events = await (await client.get("/api/events")).json()
        assert events and events[0]["kind"] == "sensor_fault"


async def test_crashing_sensor_is_reported_not_fatal():
    cfg = Config()
    async with make_client(cfg, CrashingSource) as client:
        for _ in range(50):
            st = await (await client.get("/api/status")).json()
            if st and st["state"] == "sensor_fault":
                break
            await asyncio.sleep(0.1)
        assert st["state"] == "sensor_fault"
        assert "SPI device not found" in st["message"]
        assert (await (await client.get("/api/health")).json())["ok"] is False


def test_loopback_detection():
    assert is_loopback("127.0.0.1") and is_loopback("localhost") and is_loopback("::1")
    assert not is_loopback("0.0.0.0") and not is_loopback("192.168.1.20")


def test_refuses_network_listen_without_token(monkeypatch):
    monkeypatch.delenv("BREATHMON_TOKEN", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["--source", "sim", "--listen", "0.0.0.0"])
    assert "token" in str(exc.value)
