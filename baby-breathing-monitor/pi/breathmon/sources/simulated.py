"""Synthetic A111-like IQ data, for developing and testing without the sensor.

It models one reflector (the chest) whose distance moves with breathing, a
small heartbeat component, a strong static reflector (mattress / crib) and
receiver noise. It is a rough physical model, good enough to exercise the
signal chain and alarm logic. It is not a substitute for testing with the
real sensor.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from ..config import SensorConfig
from .base import Frame, Source

WAVELENGTH_M = 299_792_458 / 60.5e9  # ~4.96 mm
DEPTH_STEP_M = 0.000484  # roughly the A111 IQ depth resolution


@dataclass(frozen=True)
class Segment:
    """One stretch of a scenario.

    kind: "breathing", "apnea" (still, heart beating, no breathing),
          "motion" (baby moving), or "empty" (no baby in range).
    """

    kind: str
    duration_s: float
    bpm: float = 40.0
    # Peak chest displacement for breathing, metres. Newborns: a fraction of a mm.
    depth_m: float = 0.0004

    def __post_init__(self) -> None:
        if self.kind not in {"breathing", "apnea", "motion", "empty"}:
            raise ValueError(f"unknown segment kind {self.kind!r}")


@dataclass
class Scenario:
    segments: Sequence[Segment]
    loop: bool = False
    chest_distance_m: float = 0.55
    heart_bpm: float = 130.0
    noise: float = 0.25
    seed: int | None = 0

    @property
    def duration_s(self) -> float:
        return sum(s.duration_s for s in self.segments)

    @classmethod
    def demo(cls) -> Scenario:
        """A looping mix of normal breathing, wriggling and one pause."""
        return cls(
            segments=[
                Segment("breathing", 60, bpm=38),
                Segment("motion", 4),
                Segment("breathing", 45, bpm=46),
                Segment("apnea", 25),
                Segment("breathing", 60, bpm=42),
            ],
            loop=True,
            seed=None,
        )


class SimulatedSource(Source):
    def __init__(self, scenario: Scenario, sensor: SensorConfig | None = None, realtime: bool = False):
        self.scenario = scenario
        self.sensor = sensor or SensorConfig()
        self.update_rate_hz = float(self.sensor.update_rate_hz)
        self.realtime = realtime
        self._stop = threading.Event()

    def describe(self) -> str:
        return f"simulated ({self.scenario.duration_s:.0f} s scenario{', looping' if self.scenario.loop else ''})"

    def stop(self) -> None:
        self._stop.set()

    def frames(self) -> Iterator[Frame]:
        sc = self.scenario
        rng = np.random.default_rng(sc.seed)
        fs = self.update_rate_hz
        depths = np.arange(self.sensor.range_start_m, self.sensor.range_end_m, DEPTH_STEP_M)
        pulse_w = 0.02  # echo envelope width (m)

        chest_env = np.exp(-(((depths - sc.chest_distance_m) / pulse_w) ** 2))
        mattress_d = sc.chest_distance_m + 0.08
        mattress = 1.5 * np.exp(-(((depths - mattress_d) / pulse_w) ** 2)) * np.exp(
            1j * 4 * np.pi * mattress_d / WAVELENGTH_M
        )

        t0_wall = time.monotonic()
        n = 0
        breath_phase = 0.0
        heart_phase = 0.0
        wander = vel = 0.0

        while not self._stop.is_set():
            for seg in sc.segments:
                wander = vel = 0.0
                steps = round(seg.duration_s * fs)
                for _ in range(steps):
                    if self._stop.is_set():
                        return
                    t = n / fs
                    # Slow natural rate variation (+-8 %).
                    rate = seg.bpm / 60.0 * (1.0 + 0.08 * np.sin(2 * np.pi * t / 37.0))
                    heart_phase += 2 * np.pi * (sc.heart_bpm / 60.0) / fs
                    heart = 0.00003 * np.sin(heart_phase)

                    amp = 1.0
                    if seg.kind == "breathing":
                        breath_phase += 2 * np.pi * rate / fs
                        # Slightly asymmetric breath shape (adds harmonics).
                        disp = seg.depth_m * (np.sin(breath_phase) + 0.25 * np.sin(2 * breath_phase + 0.6))
                    elif seg.kind == "apnea":
                        disp = 0.0
                    elif seg.kind == "motion":
                        # Wriggling: smooth random movement of a few cm/s.
                        vel = float(np.clip(vel + rng.normal(0, 0.004), -0.05, 0.05))
                        wander = float(np.clip(wander + vel / fs, -0.03, 0.03))
                        disp = wander
                    else:  # empty
                        disp, heart, amp = 0.0, 0.0, 0.0

                    d = sc.chest_distance_m + disp + heart
                    chest = amp * chest_env * np.exp(1j * 4 * np.pi * d / WAVELENGTH_M)
                    noise = sc.noise * (rng.standard_normal(depths.size) + 1j * rng.standard_normal(depths.size)) / np.sqrt(2)
                    sweep = chest + mattress + noise

                    if self.realtime:
                        delay = t0_wall + n / fs - time.monotonic()
                        if delay > 0:
                            time.sleep(delay)
                    yield Frame(t, sweep)
                    n += 1
            if not sc.loop:
                return
