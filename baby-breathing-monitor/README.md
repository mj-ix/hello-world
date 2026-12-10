# Baby breathing monitor (60 GHz radar)

A contact-free breathing monitor for a crib, built on the Acconeer A111 60 GHz
pulsed radar (SparkFun breakout) and a Raspberry Pi, with a phone web app and
alerts.

This folder lives in the `hello-world` repo for now. Commands below are run
from inside `baby-breathing-monitor/`.

> **This is a hobby project, not a medical device.** It can miss events and
> raise false alarms. It does not replace safe-sleep practices, adult
> supervision, or a medical-grade monitor prescribed by a doctor.

## How it fits together

```
 A111 radar ──SPI── Raspberry Pi Zero 2 W ─────────── Wi-Fi ──────────┐
                    • Acconeer exploration server (driver)            │
                    • breathmon service (this repo, pi/)              ├── phone web app (step 3)
                      - breathing rate, movement, alarm logic         ├── ntfy push alerts (step 4)
                      - HTTP + WebSocket live feed                    └── ESP32-S3 bedside display / buzzer (step 4)
```

## Status

| Step | What | State |
|---|---|---|
| 1 | A111 streaming on the Pi, adult test | ready to try, see [docs/pi-setup.md](docs/pi-setup.md) |
| 2 | Breathing service + live data feed | done (tested on simulated data) |
| 3 | Phone web app (HTTPS, login) | next |
| 4 | Alerts (ntfy), ESP32 bedside unit, watchdog | later |
| 5 | Supervised test nights, tuning | later |

## The Pi service (`pi/`)

* `breathmon/processing.py` estimates the breathing rate from the radar echo
  phase (method from Acconeer's sleep-breathing reference, see
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)), plus a movement index and
  breathing amplitude.
* `breathmon/monitor.py` turns that into a state: `starting`, `breathing`,
  `moving`, `checking`, `no_breathing` (alarm) or `sensor_fault` (alarm).
  The alarm fires after 20 s with neither breathing nor movement. A lost
  sensor is an alarm too, so the monitor never fails silently.
* `breathmon/server.py` serves `/api/health`, `/api/status`, `/api/events`,
  a `/ws` WebSocket feed, and a small developer page at `/`.
* `breathmon/sources/` has the real sensor source and a simulator, so all of
  this runs and is tested without hardware.

### Try it on any computer

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e './pi[dev]'
python -m breathmon --source sim        # then open http://127.0.0.1:8080
cd pi && python -m pytest               # tests
```

The simulator loops through normal breathing, wriggling and a 25 s pause, so
you can watch the alarm trigger and clear.

### Security defaults

* Listens on localhost only unless told otherwise.
* Refuses to listen on the network without an access token.
* No cloud services, nothing exposed to the internet. Remote viewing will go
  through a VPN (Tailscale), never router port forwarding.
