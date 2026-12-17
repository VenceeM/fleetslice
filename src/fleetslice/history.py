"""Simple statistics over the print records kept by the inventory module."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace

from fleetslice import costs
from fleetslice.inventory import Record


@dataclass(frozen=True)
class Stats:
    done: int
    failed: int
    cancelled: int
    hours: float  # printing time of done and failed prints, where known
    grams: float  # filament of successful prints
    grams_by_material: dict[str, float]
    cost: float  # filament of successful prints, and electricity for the hours

    @property
    def success_rate(self) -> float | None:
        """Share of prints that succeeded, 0 to 1; cancelled ones are not counted."""
        finished = self.done + self.failed
        return self.done / finished if finished else None


def cost_of(record: Record, prices: costs.Prices) -> costs.Cost:
    """A record's cost. A spool's own price beats the general one for its toolhead."""
    general = prices.per_kg or (0.0,)
    per_kg = tuple(
        price if price is not None else general[min(head, len(general) - 1)]
        for head, price in enumerate(record.prices)
    )
    grams = record.grams if record.outcome == "done" else ()
    return costs.estimate(grams, record.seconds, replace(prices, per_kg=per_kg or general))


def summarize(
    records: Sequence[Record],
    prices: costs.Prices | None = None,
    *,
    since: float = 0.0,
    printer: str | None = None,
) -> Stats:
    """Totals of the records finished at or after since, on one printer or all."""
    prices = prices or costs.Prices()
    chosen = [r for r in records if r.finished >= since and printer in (None, r.printer)]
    outcomes = Counter(record.outcome for record in chosen)
    materials: Counter = Counter()
    for record in chosen:
        if record.outcome == "done":
            for material, grams in zip(record.materials, record.grams, strict=True):
                if grams:
                    materials[material] += grams
    return Stats(
        outcomes["done"],
        outcomes["failed"],
        outcomes["cancelled"],
        sum(r.seconds for r in chosen if r.outcome != "cancelled") / 3600,
        sum(materials.values()),
        dict(materials),
        sum(cost_of(r, prices).total for r in chosen if r.outcome != "cancelled"),
    )
