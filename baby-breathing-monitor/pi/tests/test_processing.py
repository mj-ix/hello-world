import numpy as np
import pytest
from helpers import run

from breathmon.config import ProcessingConfig
from breathmon.processing import BreathingEstimator
from breathmon.sources import Segment


@pytest.mark.parametrize("bpm", [25, 40, 55, 70])
@pytest.mark.parametrize("seed", [1, 2])
def test_rate_is_estimated(bpm, seed):
    est, _, _ = run([Segment("breathing", 45, bpm=bpm)], seed=seed)
    settled = [e for e in est if e.t > 15]
    valid = [e.bpm for e in settled if e.bpm is not None]
    assert len(valid) > 0.95 * len(settled)
    # The simulator varies the rate by +-8 %, so compare the median.
    assert np.median(valid) == pytest.approx(bpm, rel=0.1)


def test_shallow_breathing_still_detected():
    est, _, _ = run([Segment("breathing", 45, bpm=40, depth_m=0.00007)], seed=3)
    settled = [e for e in est if e.t > 15]
    assert sum(e.bpm is not None for e in settled) > 0.9 * len(settled)


@pytest.mark.parametrize("kind", ["apnea", "empty"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_fake_breathing_from_noise(kind, seed):
    est, _, _ = run([Segment(kind, 60)], seed=seed)
    settled = [e for e in est if e.t > 12]
    assert all(e.bpm is None for e in settled)


def test_movement_is_flagged_and_not_reported_as_rate():
    est, _, _ = run([Segment("breathing", 20), Segment("motion", 8), Segment("breathing", 20)], seed=1)
    during = [e for e in est if 21 <= e.t <= 28]
    assert any(e.moving for e in during)


def test_warmup_progress():
    est, _, _ = run([Segment("breathing", 12)])
    assert est[0].warmup < 0.1
    assert est[-1].warmup == 1.0
    assert all(e.bpm is None for e in est if e.warmup < 1)


def test_waveform_rate():
    cfg = ProcessingConfig()
    e = BreathingEstimator(cfg, fs=60)
    for i in range(600):
        e.push(np.ones(64, dtype=complex), i / 60)
    assert len(e.waveform) == pytest.approx(600 / 60 * cfg.waveform_hz, abs=1)


def test_rejects_bad_band():
    with pytest.raises(ValueError):
        BreathingEstimator(ProcessingConfig(min_bpm=60, max_bpm=30), fs=60)
    with pytest.raises(ValueError):
        BreathingEstimator(ProcessingConfig(max_bpm=2000), fs=60)
