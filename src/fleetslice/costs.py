"""What a print costs in filament and electricity."""

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Prices:
    """User-set prices, in whatever currency the user thinks in."""

    per_kg: tuple[float, ...] = (20.0,)  # one per toolhead; the last covers the rest
    per_kwh: float = 0.15
    watts: float = 150.0  # average draw while printing; an assumption, measure if it matters


@dataclass(frozen=True)
class Cost:
    filament: tuple[float, ...]  # one per toolhead
    electricity: float
    kwh: float

    @property
    def total(self) -> float:
        return sum(self.filament) + self.electricity


def estimate(tool_grams: Sequence[float], seconds: float | None, prices: Prices) -> Cost:
    """Cost of a print, from `Toolpaths.tool_grams` and `Toolpaths.time_seconds`."""
    last = len(prices.per_kg) - 1
    filament = tuple(
        grams / 1000 * prices.per_kg[min(index, last)] if last >= 0 else 0.0
        for index, grams in enumerate(tool_grams)
    )
    kwh = prices.watts * (seconds or 0) / 3_600_000
    return Cost(filament, kwh * prices.per_kwh, kwh)
