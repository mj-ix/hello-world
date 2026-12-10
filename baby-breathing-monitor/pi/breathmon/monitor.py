"""Turns breathing estimates into a status and an alarm decision."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from enum import Enum

import numpy as np

from .config import MonitorConfig
from .processing import Estimate


class State(str, Enum):
    STARTING = "starting"          # estimation window still filling
    BREATHING = "breathing"        # clear breathing rhythm
    MOVING = "moving"              # body movement (alive, rate unreliable)
    CHECKING = "checking"          # no clear breathing yet, under the alarm time
    NO_BREATHING = "no_breathing"  # ALARM: nothing for no_breathing_alarm_s
    SENSOR_FAULT = "sensor_fault"  # ALARM: no data from the sensor


ALARM_STATES = {State.NO_BREATHING, State.SENSOR_FAULT}


@dataclass(frozen=True)
class Status:
    t: float
    state: State
    alarm: bool
    # Smoothed breaths per minute while breathing, else None.
    bpm: float | None
    # Seconds since breathing or movement was last seen.
    quiet_s: float
    snr: float
    motion: float
    amplitude: float
    warmup: float
    message: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d


@dataclass(frozen=True)
class Event:
    t: float
    kind: str  # "alarm_start", "alarm_end", "sensor_fault", "sensor_ok"
    state: State
    message: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["state"] = self.state.value
        return d


class Monitor:
    def __init__(self, cfg: MonitorConfig):
        self.cfg = cfg
        self.events: deque[Event] = deque(maxlen=500)
        self.total_events = 0
        self._last_alive: float | None = None
        self._last_motion = -np.inf
        self._baseline_amp: float | None = None
        self._recent_bpm: deque[tuple[float, float]] = deque()
        self._last_state: State | None = None

    def update(self, e: Estimate) -> Status:
        cfg = self.cfg
        if self._last_alive is None or self._last_state == State.SENSOR_FAULT:
            # Fresh start (or recovering from a fault): give the window time to fill.
            self._last_alive = e.t

        if e.moving:
            self._last_motion = e.t
        in_motion = (e.t - self._last_motion) < cfg.motion_grace_s

        amp_ok = self._baseline_amp is None or e.amplitude >= cfg.amplitude_drop_ratio * self._baseline_amp
        breathing = e.bpm is not None and not in_motion and amp_ok

        if breathing:
            # Track the normal breathing amplitude (about a 1 minute average).
            if self._baseline_amp is None:
                self._baseline_amp = e.amplitude
            else:
                self._baseline_amp += 0.003 * (e.amplitude - self._baseline_amp)
            self._recent_bpm.append((e.t, e.bpm))

        while self._recent_bpm and e.t - self._recent_bpm[0][0] > 5.0:
            self._recent_bpm.popleft()

        if e.warmup < 1.0 or breathing or in_motion:
            self._last_alive = e.t
        quiet = e.t - self._last_alive

        if e.warmup < 1.0:
            state, msg = State.STARTING, f"Starting up ({e.warmup:.0%})"
        elif in_motion:
            state, msg = State.MOVING, "Movement detected"
        elif breathing:
            state, msg = State.BREATHING, "Breathing"
        elif quiet < cfg.no_breathing_alarm_s:
            state, msg = State.CHECKING, f"No clear breathing for {quiet:.0f} s"
        else:
            state, msg = State.NO_BREATHING, f"No breathing or movement detected for {quiet:.0f} s"

        bpm = None
        if state == State.BREATHING and self._recent_bpm:
            bpm = round(float(np.median([b for _, b in self._recent_bpm])), 1)

        return self._emit(
            Status(e.t, state, state in ALARM_STATES, bpm, round(quiet, 1), round(e.snr, 1),
                   round(e.motion, 2), round(e.amplitude, 4), round(e.warmup, 2), msg)
        )

    def sensor_fault(self, t: float, reason: str) -> Status:
        return self._emit(
            Status(t, State.SENSOR_FAULT, True, None, 0.0, 0.0, 0.0, 0.0, 0.0, f"Sensor problem: {reason}")
        )

    def _emit(self, s: Status) -> Status:
        prev = self._last_state
        if s.state != prev:
            if s.state == State.SENSOR_FAULT:
                self._event(s, "sensor_fault", s.message)
            elif prev == State.SENSOR_FAULT:
                self._event(s, "sensor_ok", "Sensor data is back")
            if s.state == State.NO_BREATHING:
                self._event(s, "alarm_start", s.message)
            elif prev == State.NO_BREATHING:
                self._event(s, "alarm_end", f"Cleared: {s.message}")
        self._last_state = s.state
        return s

    def _event(self, s: Status, kind: str, message: str) -> None:
        self.events.append(Event(s.t, kind, s.state, message))
        self.total_events += 1
