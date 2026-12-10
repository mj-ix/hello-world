from __future__ import annotations

from breathmon.config import Config
from breathmon.monitor import Monitor, Status
from breathmon.processing import BreathingEstimator, Estimate
from breathmon.sources import Scenario, Segment, SimulatedSource


def run(segments: list[Segment], cfg: Config | None = None, seed: int = 0, **scenario_kw):
    """Run a scenario offline (faster than real time). Returns (estimates, statuses)."""
    cfg = cfg or Config()
    src = SimulatedSource(Scenario(segments, seed=seed, **scenario_kw), cfg.sensor)
    est = BreathingEstimator(cfg.processing, src.update_rate_hz, cfg.monitor.amplitude_window_s)
    mon = Monitor(cfg.monitor)
    estimates: list[Estimate] = []
    statuses: list[Status] = []
    for f in src.frames():
        e = est.push(f.sweep, f.t)
        est.waveform.clear()
        if e is not None:
            estimates.append(e)
            statuses.append(mon.update(e))
    return estimates, statuses, mon
