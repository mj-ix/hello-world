"""Breathing-rate estimation from A111 IQ sweeps.

The approach follows Acconeer's A111 "sleep breathing" reference algorithm
(see THIRD_PARTY_NOTICES.md): track the phase of the radar echo from the
chest, band-pass it to the breathing band, and find the dominant frequency.
It is re-implemented here with infant defaults, a streaming filter for the
live waveform, a movement index and a breathing amplitude measure.

At 60 GHz the wavelength is about 5 mm, so 1 mm of chest movement is roughly
2.5 rad of phase. That is why the phase is so sensitive to breathing.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from scipy import signal

from .config import ProcessingConfig


@dataclass(frozen=True)
class Estimate:
    t: float
    # 0..1 while the first window fills, then 1.0.
    warmup: float
    # Breaths per minute, or None when no clear breathing signal was found.
    bpm: float | None
    # Strongest frequency in the band even if it was rejected, for debugging.
    peak_bpm: float | None
    # Spectral peak divided by the noise floor.
    snr: float
    # Phase speed in rad/s (90th percentile over the last second).
    motion: float
    # RMS of the breathing-band waveform over the last few seconds (radians).
    amplitude: float
    # True when motion is above the movement threshold.
    moving: bool


class BreathingEstimator:
    """Feed it one sweep at a time; it returns an Estimate every ``hop_s``."""

    def __init__(self, cfg: ProcessingConfig, fs: float, amplitude_window_s: float = 4.0):
        if cfg.min_bpm <= 0 or cfg.max_bpm <= cfg.min_bpm:
            raise ValueError("min_bpm/max_bpm must be positive and ordered")
        self.cfg = cfg
        self.fs = float(fs)
        self.f_lo = cfg.min_bpm / 60.0
        self.f_hi = cfg.max_bpm / 60.0
        if self.f_hi >= self.fs / 2:
            raise ValueError("max_bpm is too high for the sweep rate")

        # IQ low-pass (Acconeer uses a 40 ms time constant).
        self._alpha_iq = float(np.exp(-2.0 / (self.fs * 0.04)))
        # The phase is measured against a slowly updated reference echo
        # (~30 s time constant) so it follows posture drift without adding
        # noise. Summing sweep-to-sweep phase steps instead turns receiver
        # noise into a random walk that looks like slow breathing.
        self._beta_ref = 1.0 / (self.fs * 30.0)

        self._sos = signal.butter(4, [self.f_lo, self.f_hi], btype="bandpass", fs=self.fs, output="sos")
        self._zi = signal.sosfilt_zi(self._sos) * 0.0

        self._n_window = round(cfg.window_s * self.fs)
        self._n_hop = max(1, round(cfg.hop_s * self.fs))
        self._n_amp = max(1, round(amplitude_window_s * self.fs))
        self._wave_every = max(1, round(self.fs / cfg.waveform_hz))
        # Decimate to roughly 10 Hz before the spectrum; plenty for <= 1.3 Hz.
        self._spec_decim = max(1, int(self.fs // 10))
        self._nfft = 1024

        self._filtered: deque[float] = deque(maxlen=self._n_window)
        self._speed: deque[float] = deque(maxlen=max(1, int(self.fs)))
        self._iq: np.ndarray | None = None
        self._ref: np.ndarray | None = None
        self._angle = 0.0
        self._phi = 0.0
        self._count = 0
        self.waveform: list[tuple[float, float]] = []

    def reset(self) -> None:
        self.__init__(self.cfg, self.fs, self._n_amp / self.fs)

    def push(self, sweep: np.ndarray, t: float) -> Estimate | None:
        """Add one complex IQ sweep taken at time ``t`` (seconds).

        New waveform samples are appended to ``self.waveform`` as (t, value);
        the caller drains that list.
        """
        x = np.asarray(sweep, dtype=np.complex128)[:: self.cfg.depth_downsample]

        if self._iq is None or self._iq.shape != x.shape:
            self._iq = x
            self._ref = x.copy()
            self._angle = 0.0
            self._phi = 0.0
            self._count = 0
            return None

        cur = self._alpha_iq * self._iq + (1.0 - self._alpha_iq) * x
        self._iq = cur
        self._ref = (1.0 - self._beta_ref) * self._ref + self._beta_ref * cur

        # Echo phase relative to the reference, weighted by echo strength
        # across the distance window, then unwrapped.
        angle = float(np.angle(np.mean(cur * np.conj(self._ref))))
        dphi = (angle - self._angle + np.pi) % (2 * np.pi) - np.pi
        self._angle = angle
        self._phi += dphi
        self._speed.append(abs(dphi) * self.fs)

        y, self._zi = signal.sosfilt(self._sos, [self._phi], zi=self._zi)
        yv = float(y[0])
        self._filtered.append(yv)

        self._count += 1
        if self._count % self._wave_every == 0:
            self.waveform.append((t, yv))

        if self._count % self._n_hop != 0:
            return None
        return self._estimate(t)

    def _estimate(self, t: float) -> Estimate:
        motion = float(np.percentile(self._speed, 90)) if self._speed else 0.0
        recent = np.fromiter(self._filtered, dtype=float)[-self._n_amp :]
        amplitude = float(np.sqrt(np.mean(recent**2))) if recent.size else 0.0
        moving = motion > self.cfg.motion_rad_per_s

        warmup = min(1.0, self._count / self._n_window)
        if warmup < 1.0:
            return Estimate(t, warmup, None, None, 0.0, motion, amplitude, moving)

        z = np.fromiter(self._filtered, dtype=float)[:: self._spec_decim]
        fs_d = self.fs / self._spec_decim
        z = (z - z.mean()) * np.hanning(z.size)
        power = np.abs(np.fft.rfft(z, n=self._nfft)) ** 2
        freqs = np.fft.rfftfreq(self._nfft, d=1.0 / fs_d)

        band = (freqs >= self.f_lo) & (freqs <= self.f_hi)
        bp, bf = power[band], freqs[band]
        k = int(np.argmax(bp))
        peak_f = _quadratic_peak(bf, bp, k)

        # Noise floor: median power in the band away from the peak's main lobe.
        lobe = 2.0 / self.cfg.window_s
        off_peak = bp[np.abs(bf - bf[k]) > lobe]
        noise = float(np.median(off_peak)) if off_peak.size else float(np.median(bp))
        snr = float(bp[k] / noise) if noise > 0 else 0.0

        valid = (not moving) and snr >= self.cfg.min_snr and self.f_lo <= peak_f <= self.f_hi
        bpm = peak_f * 60.0 if valid else None
        return Estimate(t, 1.0, bpm, peak_f * 60.0, snr, motion, amplitude, moving)


def _quadratic_peak(f: np.ndarray, p: np.ndarray, k: int) -> float:
    """Refine a spectral peak position with parabolic interpolation (log power)."""
    if 0 < k < len(p) - 1 and np.all(p[k - 1 : k + 2] > 0):
        a, b, c = np.log(p[k - 1 : k + 2])
        denom = a - 2 * b + c
        if denom != 0:
            offset = 0.5 * (a - c) / denom
            return float(f[k] + offset * (f[1] - f[0]))
    return float(f[k])
