"""Common interface for anything that produces radar sweeps."""

from __future__ import annotations

import abc
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Frame:
    # Seconds, monotonic within one source run.
    t: float
    # Complex IQ sweep over the configured distance window.
    sweep: np.ndarray


class Source(abc.ABC):
    """A blocking frame source. The service runs it in a background thread."""

    #: Sweeps per second.
    update_rate_hz: float

    @abc.abstractmethod
    def frames(self) -> Iterator[Frame]:
        """Yield frames until stopped. May raise on sensor errors."""

    def stop(self) -> None:
        """Ask ``frames()`` to finish soon. Called from another thread."""

    def describe(self) -> str:
        return type(self).__name__
