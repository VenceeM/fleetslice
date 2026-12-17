"""Filament spools and the record of finished prints, kept together in usage.json.

One file, so a print's record and what it took off the spools are saved in one step. Weights are
the slicer's estimates; a failed print takes nothing off, as how far it got is not known.
"""

import contextlib
import json
import math
import os
import time
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from fleetslice import config

RECORD_LIMIT = 10_000


class InventoryError(ValueError):
    """A spool request that cannot be carried out."""


@dataclass(frozen=True)
class Spool:
    id: str
    name: str
    material: str
    weight: float  # g of filament when full
    remaining: float  # g left
    colour: str | None = None  # "#RRGGBB"
    price_per_kg: float | None = None
    printer: str | None = None  # where it is loaded
    head: int = 0  # toolhead, counting from 0


@dataclass(frozen=True)
class Record:
    """One finished, failed or abandoned print."""

    run_id: str
    name: str
    printer: str
    outcome: str  # "done", "failed" or "cancelled"
    finished: float  # time.time()
    seconds: float  # printing time; 0 if unknown
    grams: tuple[float, ...] = ()  # per toolhead; the slicer's estimate for the whole print
    materials: tuple[str, ...] = ()  # per toolhead, "" where unused
    prices: tuple[float | None, ...] = ()  # per kg, from the spool loaded at the time


@dataclass
class Usage:
    spools: dict[str, Spool] = field(default_factory=dict)
    records: list[Record] = field(default_factory=list)  # oldest first
    hold_when_low: bool = True  # keep the queue from printing what a spool cannot finish

    def spool_at(self, printer: str, head: int) -> Spool | None:
        return next(
            (s for s in self.spools.values() if s.printer == printer and s.head == head), None
        )

    def shortages(self, printer: str, tools: Sequence) -> list[str]:
        """Spools on this printer with less than the job needs. tools: print_queue.Tool.

        Nothing is said about a toolhead with no spool assigned, or a job of unknown weight.
        """
        found = []
        for tool in tools:
            spool = self.spool_at(printer, tool.index)
            if spool and tool.grams is not None and tool.grams > spool.remaining + 0.05:
                found.append(
                    f"toolhead {tool.index + 1}: {spool.name} has {spool.remaining:.0f} g left, "
                    f"the print needs {tool.grams:.0f} g"
                )
        return found


def _amount(value: float, what: str) -> float:
    value = float(value)
    if not (math.isfinite(value) and 0 <= value <= 1e6):
        raise InventoryError(f"{what} must be a number from 0 up")
    return value


def _checked(spool: Spool) -> Spool:
    if not spool.name.strip() or not spool.material.strip():
        raise InventoryError("a spool needs a name and a material")
    price = spool.price_per_kg
    return replace(
        spool,
        weight=_amount(spool.weight, "weight"),
        remaining=_amount(spool.remaining, "remaining weight"),
        price_per_kg=None if price is None else _amount(price, "price"),
        head=int(spool.head),
    )


class Inventory:
    """usage.json on disk. Every method reads and writes it under a lock."""

    def __init__(self, folder: Path | None = None) -> None:
        folder = folder or config.config_file().parent
        self.path = folder / "usage.json"

    @contextlib.contextmanager
    def _edit(self) -> Iterator[Usage]:
        from fleetslice.print_queue import file_lock  # print_queue imports this module

        with file_lock(self.path.with_name("usage.lock"), wait=30):
            usage = self._load()
            before = _encode(usage)
            yield usage
            after = _encode(usage)
            if after != before:
                config.write_private(self.path, after)

    def _load(self) -> Usage:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            spools = {item["id"]: _checked(Spool(**item)) for item in data["spools"]}
            records = [
                Record(**{**item, **{k: tuple(item[k]) for k in ("grams", "materials", "prices")}})
                for item in data["records"]
            ]
            return Usage(spools, records, data["hold_when_low"] is True)
        except FileNotFoundError:
            return Usage()
        except (ValueError, KeyError, TypeError, AttributeError):
            # Kept for the user to look at, never overwritten.
            os.replace(self.path, self.path.with_name(f"usage.json.damaged-{uuid.uuid4().hex[:8]}"))
            return Usage()

    def load(self) -> Usage:
        with self._edit() as usage:
            return usage

    def add(
        self,
        name: str,
        material: str,
        weight: float,
        *,
        remaining: float | None = None,
        colour: str | None = None,
        price_per_kg: float | None = None,
    ) -> Spool:
        spool = _checked(Spool(
            uuid.uuid4().hex[:8], name, material, weight,
            weight if remaining is None else remaining, colour, price_per_kg,
        ))
        with self._edit() as usage:
            usage.spools[spool.id] = spool
        return spool

    def update(self, spool_id: str, **changes: object) -> Spool:
        """Change a spool, for example remaining= after weighing it."""
        with self._edit() as usage:
            if spool_id not in usage.spools:
                raise InventoryError(f"no spool {spool_id}")
            spool = _checked(replace(usage.spools[spool_id], **changes))
            usage.spools[spool_id] = spool
        return spool

    def assign(self, spool_id: str, printer: str | None, head: int = 0) -> None:
        """Say which toolhead a spool is loaded in; printer None takes it off."""
        with self._edit() as usage:
            if spool_id not in usage.spools:
                raise InventoryError(f"no spool {spool_id}")
            if printer and (old := usage.spool_at(printer, head)):
                usage.spools[old.id] = replace(old, printer=None, head=0)
            usage.spools[spool_id] = replace(usage.spools[spool_id], printer=printer, head=head)

    def remove(self, spool_id: str) -> None:
        with self._edit() as usage:
            usage.spools.pop(spool_id, None)

    def set_hold_when_low(self, on: bool) -> None:
        with self._edit() as usage:
            usage.hold_when_low = bool(on)

    def record(self, runs: Sequence) -> None:
        """Note finished print_queue.Runs, taking what "done" ones used off the spools.

        A run already recorded is ignored, so calling this twice does no harm.
        """
        if not runs:
            return
        with self._edit() as usage:
            known = {record.run_id for record in usage.records}
            for run in runs:
                # One abandoned before it ever printed is not a print.
                if run.id in known or (run.state == "cancelled" and not run.started):
                    continue
                size = max((tool.index + 1 for tool in run.tools), default=0)
                grams, materials = [0.0] * size, [""] * size
                prices: list[float | None] = [None] * size
                for tool in run.tools:
                    grams[tool.index] = tool.grams or 0.0
                    materials[tool.index] = tool.material
                    spool = usage.spool_at(run.printer, tool.index)
                    if not spool:
                        continue
                    prices[tool.index] = spool.price_per_kg
                    if run.state == "done" and tool.grams:
                        usage.spools[spool.id] = replace(
                            spool, remaining=max(0.0, round(spool.remaining - tool.grams, 2))
                        )
                finished = run.changed or time.time()
                # The clock is only trusted when the printer itself reported the ending.
                if run.started and run.message.startswith(("printed", "the print ended")):
                    seconds = max(0.0, finished - run.started)
                else:
                    seconds = (run.seconds or 0) if run.state == "done" else 0
                usage.records.append(Record(
                    run.id, run.job_name, run.printer, run.state, finished, float(seconds),
                    tuple(grams), tuple(materials), tuple(prices),
                ))
                known.add(run.id)
            del usage.records[:-RECORD_LIMIT]


def _encode(usage: Usage) -> str:
    return json.dumps(
        {
            "version": 1,
            "spools": [asdict(spool) for spool in usage.spools.values()],
            "records": [asdict(record) for record in usage.records],
            "hold_when_low": usage.hold_when_low,
        },
        indent=1,
    )
