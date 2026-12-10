"""Settings for the breathing monitor.

Every value has an infant-oriented default. Override any of them in a TOML file
(see ``config.example.toml``) and pass it with ``--config``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any


@dataclass
class SensorConfig:
    """Acconeer A111 IQ service settings."""

    # Distance window from the sensor face to look for the chest, in metres.
    # Mount the sensor so the baby's chest sits inside this window.
    range_start_m: float = 0.3
    range_end_m: float = 0.9
    # Sweeps per second. 60 Hz is plenty for breathing and light for a Pi Zero 2 W.
    update_rate_hz: float = 60.0
    # Receiver gain, 0..1. Lower it if the signal saturates at close range.
    gain: float = 0.6
    # Host and port of Acconeer's exploration server running on the Pi.
    host: str = "localhost"


@dataclass
class ProcessingConfig:
    """Breathing-rate estimation settings."""

    # Length of the window used to estimate the rate, in seconds. Shorter reacts
    # faster, longer is steadier. 10 s gives 6 breaths/min raw resolution,
    # interpolation refines that.
    window_s: float = 10.0
    # How often a new estimate is produced, in seconds.
    hop_s: float = 0.2
    # Breathing band. Newborns normally breathe 30-60 breaths/min, so the band
    # is 15-78 breaths/min to leave headroom on both sides.
    min_bpm: float = 15.0
    max_bpm: float = 78.0
    # Keep every Nth depth point before averaging (speed vs. sensitivity).
    depth_downsample: int = 8
    # A spectral peak must be this many times above the noise floor to count
    # as breathing.
    min_snr: float = 50.0
    # Echo phase speed (rad/s) above which we call it body movement rather than
    # breathing. Static clutter (mattress, crib) compresses the measured speed,
    # so this needs tuning on the real setup: watch the "motion" value while
    # the baby lies still and while they wriggle, and put it in between.
    motion_rad_per_s: float = 10.0
    # Waveform sample rate sent to the app.
    waveform_hz: float = 10.0


@dataclass
class MonitorConfig:
    """Alarm logic."""

    # Raise the alarm after this many seconds with neither breathing nor
    # movement detected. Clinical apnea monitors typically use 20 s.
    no_breathing_alarm_s: float = 20.0
    # Seconds of "probably fine" status we allow after movement while the
    # estimation window fills with clean data again.
    motion_grace_s: float = 10.0
    # Breathing counts as stopped early if the last few seconds of waveform
    # drop below this fraction of the recent normal breathing amplitude.
    amplitude_drop_ratio: float = 0.2
    amplitude_window_s: float = 4.0
    # No frames from the sensor for this long means a sensor fault.
    sensor_timeout_s: float = 3.0


@dataclass
class ServerConfig:
    # Listen on localhost only by default. Use 0.0.0.0 to reach it from the
    # home Wi-Fi, and set a token when you do.
    host: str = "127.0.0.1"
    port: int = 8080
    # If set, every API and WebSocket request must present this token.
    token: str | None = None
    # Seconds of waveform history sent to a client when it connects.
    history_s: float = 60.0


@dataclass
class Config:
    sensor: SensorConfig = field(default_factory=SensorConfig)
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)
    monitor: MonitorConfig = field(default_factory=MonitorConfig)
    server: ServerConfig = field(default_factory=ServerConfig)

    @classmethod
    def load(cls, path: str | Path | None) -> Config:
        cfg = cls()
        if path is not None:
            with open(path, "rb") as f:
                _apply(cfg, tomllib.load(f), "")
        return cfg


def _apply(obj: Any, data: dict, prefix: str) -> None:
    known = {f.name: f for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"Unknown config key: {prefix}{key}")
        current = getattr(obj, key)
        if is_dataclass(current):
            if not isinstance(value, dict):
                raise ValueError(f"Config section {prefix}{key} must be a table")
            _apply(current, value, f"{prefix}{key}.")
        else:
            setattr(obj, key, value)
