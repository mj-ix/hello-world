"""Command line entry point.

Examples
--------
Simulated sensor, open http://127.0.0.1:8080 on the same machine::

    python -m breathmon --source sim

Real A111 on the Pi, reachable from the home Wi-Fi (token required)::

    BREATHMON_TOKEN=$(python -c 'import secrets;print(secrets.token_urlsafe(24))') \\
        python -m breathmon --source acconeer --listen 0.0.0.0

Print breathing estimates to the terminal without the web server
(handy for the first bring-up on the Pi)::

    python -m breathmon --source acconeer --console
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from .config import Config


def build_source_factory(name: str, cfg: Config):
    if name == "sim":
        from .sources import Scenario, SimulatedSource

        return lambda: SimulatedSource(Scenario.demo(), cfg.sensor, realtime=True)
    if name == "acconeer":
        from .sources.acconeer import AcconeerSource

        return lambda: AcconeerSource(cfg.sensor)
    raise SystemExit(f"unknown source {name!r}")


def run_console(cfg: Config, factory) -> None:
    from .monitor import Monitor
    from .processing import BreathingEstimator

    src = factory()
    print(f"Source: {src.describe()}  (Ctrl+C to stop)")
    est = BreathingEstimator(cfg.processing, src.update_rate_hz, cfg.monitor.amplitude_window_s)
    mon = Monitor(cfg.monitor)
    n = 0
    try:
        for frame in src.frames():
            e = est.push(frame.sweep, frame.t)
            est.waveform.clear()
            if e is None:
                continue
            st = mon.update(e)
            n += 1
            if n % 5 == 0:  # once a second
                bpm = f"{st.bpm:5.1f}" if st.bpm is not None else "  -  "
                print(
                    f"{st.state.value:13s} bpm={bpm} snr={st.snr:8.1f} motion={st.motion:6.1f} "
                    f"amp={st.amplitude:.4f} quiet={st.quiet_s:4.0f}s  {st.message}",
                    flush=True,
                )
    except KeyboardInterrupt:
        pass
    finally:
        src.stop()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="breathmon", description="60 GHz radar breathing monitor (Pi service)")
    ap.add_argument("--source", choices=["sim", "acconeer"], default="sim", help="where radar data comes from")
    ap.add_argument("--config", help="TOML settings file (see config.example.toml)")
    ap.add_argument("--listen", help="address to listen on (default 127.0.0.1)")
    ap.add_argument("--port", type=int, help="HTTP port (default 8080)")
    ap.add_argument("--console", action="store_true", help="print estimates instead of running the web server")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = Config.load(args.config)
    if args.listen:
        cfg.server.host = args.listen
    if args.port:
        cfg.server.port = args.port
    cfg.server.token = os.environ.get("BREATHMON_TOKEN") or cfg.server.token

    factory = build_source_factory(args.source, cfg)
    if args.console:
        run_console(cfg, factory)
        return

    from aiohttp import web

    from .server import create_app, is_loopback
    from .service import Hub, MonitorService

    if not is_loopback(cfg.server.host) and not cfg.server.token:
        sys.exit(
            "Refusing to listen on the network without a token.\n"
            "Set BREATHMON_TOKEN (or server.token in the config file), or use --listen 127.0.0.1."
        )

    hub = Hub(cfg.server.history_s, cfg.processing.waveform_hz)
    service = MonitorService(cfg, factory, hub)
    app = create_app(cfg, service)
    print(f"Open http://{cfg.server.host}:{cfg.server.port}/" + ("?token=..." if cfg.server.token else ""))
    web.run_app(app, host=cfg.server.host, port=cfg.server.port, print=None)


if __name__ == "__main__":
    main()
