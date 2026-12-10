"""HTTP + WebSocket API.

Endpoints
---------
GET /              Minimal live debug page (the real app comes later).
GET /api/health    Is the service up, which source, current state.
GET /api/status    Latest status.
GET /api/events    Recent alarm and sensor events.
GET /ws            WebSocket: a "snapshot" on connect, then an "update"
                   about 5 times per second with new waveform samples.

Security
--------
If a token is configured, /api/* and /ws require it, either as
``Authorization: Bearer <token>`` or ``?token=<token>`` (browsers cannot set
headers on WebSockets). The server refuses to listen beyond localhost without
a token. HTTPS and proper logins come with the app (step 3).
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
from importlib import resources

from aiohttp import WSMsgType, web

from .config import Config
from .service import Hub, MonitorService

log = logging.getLogger(__name__)

HUB = web.AppKey("hub", Hub)
SERVICE = web.AppKey("service", MonitorService)
CONFIG = web.AppKey("config", Config)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@web.middleware
async def auth_middleware(request: web.Request, handler):
    token = request.app[CONFIG].server.token
    path = request.path
    if token and (path.startswith("/api/") or path == "/ws"):
        given = request.query.get("token", "")
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            given = header[7:]
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise web.HTTPUnauthorized(text="missing or wrong token")
    resp = await handler(request)
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


async def index(request: web.Request) -> web.Response:
    html = resources.files("breathmon").joinpath("static/debug.html").read_text(encoding="utf-8")
    return web.Response(text=html, content_type="text/html")


async def health(request: web.Request) -> web.Response:
    hub = request.app[HUB]
    svc = request.app[SERVICE]
    st = hub.status
    return web.json_response(
        {
            "ok": st is not None and not st.alarm,
            "source": svc.source_name,
            "state": st.state.value if st else None,
            "last_update": hub.last_update_wall,
        }
    )


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app[HUB].snapshot()["status"])


async def events(request: web.Request) -> web.Response:
    return web.json_response(list(request.app[HUB].events))


async def websocket(request: web.Request) -> web.WebSocketResponse:
    hub = request.app[HUB]
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    q = hub.subscribe()
    # Read (and ignore) client messages so close frames are noticed.
    reader = asyncio.create_task(_drain(ws))
    try:
        await ws.send_str(json.dumps(hub.snapshot()))
        while not reader.done():
            getter = asyncio.create_task(q.get())
            done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                break
            await ws.send_str(json.dumps(getter.result()))
    except (ConnectionResetError, ConnectionError):
        pass
    finally:
        hub.unsubscribe(q)
        reader.cancel()
    return ws


async def _drain(ws: web.WebSocketResponse) -> None:
    async for msg in ws:
        if msg.type == WSMsgType.ERROR:
            break


def create_app(cfg: Config, service: MonitorService) -> web.Application:
    app = web.Application(middlewares=[auth_middleware])
    app[CONFIG] = cfg
    app[HUB] = service.hub
    app[SERVICE] = service
    app.router.add_get("/", index)
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/events", events)
    app.router.add_get("/ws", websocket)

    async def on_startup(app: web.Application) -> None:
        await service.start()

    async def on_cleanup(app: web.Application) -> None:
        await service.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
