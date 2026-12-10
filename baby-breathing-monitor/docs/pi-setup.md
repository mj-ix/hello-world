# Raspberry Pi bring-up (step 1)

Goal of this step: get breathing numbers from the A111 on a Pi, tested on an
adult lying still. Do it on a **Pi 4** first (faster to work on), then move to
the **Pi Zero 2 W** for the nursery.

> The Pi Zero W (first generation) will not work: Acconeer's driver needs an
> ARMv7 or newer CPU, and the Zero W is ARMv6.

## 1. Operating system

Acconeer's A111 SDK for the Pi is built for **32-bit ARM (ARMv7)**, so use
**Raspberry Pi OS Lite (32-bit)**. Flash it with Raspberry Pi Imager, and in the
Imager settings set the hostname (e.g. `breathmon`), your Wi-Fi, a user and
enable SSH.

Then on the Pi:

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git python3-venv python3-dev build-essential unzip
sudo raspi-config nonint do_spi 0     # enable SPI
sudo reboot
```

## 2. Fit the sensor

Power off, then stack the SparkFun A111 breakout on the Pi header as in
SparkFun's guide (sensor facing up, "Pi Display" text lined up).
Guide: https://learn.sparkfun.com/tutorials/using-the-a111-pulsed-radar-sensor-with-a-raspberry-pi

## 3. Acconeer's driver and exploration server

This is the part most likely to need fiddling, because the SparkFun board is
wired differently from Acconeer's own boards.

1. Get the **A111 SDK for Raspberry Pi (ARMv7)** from Acconeer's developer site
   (free account, accept the license). It contains the driver libraries, the
   board files, and the **exploration server** that streams sensor data over a
   local socket.
2. SparkFun's guide provides a board file for their breakout
   (`acc_board_rpi_sparkx.c`) with the right pins. The exploration server has
   to be built with that board file instead of Acconeer's default one.
3. Start the server and leave it running:
   `./acc_exploration_server_a111` (exact name and path depend on the SDK version).

**If the server won't build or won't find the sensor,** stop and share the
output in the project thread. The fallback is a small C program built from
SparkFun's `sparkx_envelope_iq_example` that streams IQ data straight to this
service, which avoids the exploration server entirely.

## 4. This service

```bash
git clone -b claude/baby-breathing-monitor https://github.com/mj-ix/hello-world.git
cd hello-world/baby-breathing-monitor
python3 -m venv .venv && . .venv/bin/activate
pip install -e './pi[acconeer]'
```

First check without the sensor (simulated data):

```bash
python -m breathmon --source sim --console
```

Then with the sensor (exploration server running):

```bash
cp pi/config.example.toml pi/config.local.toml
# For an adult test set   min_bpm = 6   in [processing]
python -m breathmon --source acconeer --config pi/config.local.toml --console
```

You should see one line per second with the state, breaths per minute, SNR,
motion and amplitude.

## 5. Adult test (what to record)

Place the sensor 40-70 cm from your chest, lie still, and note:

| Test | What to look for |
|---|---|
| Breathe normally for 2 min | `breathing`, bpm matches your own count over 1 min |
| Hold your breath 25-30 s | goes to `checking`, then `no_breathing` after 20 s |
| Roll over / wave an arm | `moving`, motion value jumps (note the numbers) |
| Walk away (empty) | no fake bpm; goes to `checking` then `no_breathing` |

Send the printed lines (or a screenshot) back in the project thread. The
motion and SNR numbers tell us how to tune `motion_rad_per_s` and `min_snr`
for the real sensor.

## 6. Live view

```bash
python -m breathmon --source acconeer --config pi/config.local.toml
```

and open http://127.0.0.1:8080 on the Pi. To open it from a laptop on the
same Wi-Fi, a token is required:

```bash
export BREATHMON_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(24))')
echo $BREATHMON_TOKEN
python -m breathmon --source acconeer --config pi/config.local.toml --listen 0.0.0.0
```

then open `http://breathmon.local:8080/?token=<the token>`. HTTPS and a proper
login come in step 3 (the app). Do not forward this port on the router.
