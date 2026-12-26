"""Customer orders and the rates that price them, kept together in business.json."""

import contextlib
import csv
import datetime
import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from fleetslice import config, quoting

STATUSES = ("quoted", "confirmed", "printing", "ready", "delivered", "cancelled")
_OPEN = ("quoted", "confirmed", "printing", "ready")


class OrderError(ValueError):
    """An order request that cannot be carried out."""


@dataclass(frozen=True)
class Order:
    id: str = ""
    number: int = 0
    customer: str = ""
    contact: str = ""
    item: str = ""
    quantity: int = 1
    printed: int = 0
    total: float = 0.0  # what the customer is charged
    paid: float = 0.0
    due: str = ""  # "YYYY-MM-DD" or ""
    status: str = "confirmed"
    names: str = ""  # one personalised piece per line, see batch.parse
    notes: str = ""
    created: str = ""  # "YYYY-MM-DD"

    @property
    def balance(self) -> float:
        return round(self.total - self.paid, 2)

    def overdue(self, today: datetime.date | None = None) -> bool:
        today = today or datetime.date.today()
        unfinished = self.status in ("quoted", "confirmed", "printing")
        return unfinished and bool(self.due) and self.due < today.isoformat()


def checked(order: Order) -> Order:
    """The order, tidied. Raises OrderError for one that makes no sense."""
    if not order.customer.strip() or not order.item.strip():
        raise OrderError("an order needs a customer and an item")
    if order.status not in STATUSES:
        raise OrderError(f"unknown status {order.status}")
    if order.quantity < 1:
        raise OrderError("the quantity must be at least 1")
    if not 0 <= order.printed <= order.quantity:
        raise OrderError("printed must be between 0 and the quantity")
    if order.total < 0 or order.paid < 0:
        raise OrderError("amounts cannot be negative")
    if order.due:
        try:
            datetime.date.fromisoformat(order.due)
        except ValueError:
            raise OrderError("write the due date as YYYY-MM-DD") from None
    return order


class Book:
    """business.json on disk. Every method reads and writes it under a lock."""

    def __init__(self, folder: Path | None = None) -> None:
        self.path = (folder or config.config_file().parent) / "business.json"

    @contextlib.contextmanager
    def _edit(self) -> Iterator[dict]:
        from fleetslice.print_queue import file_lock

        with file_lock(self.path.with_name("business.lock"), wait=30):
            data = self._load()
            before = _encode(data)
            yield data
            after = _encode(data)
            if after != before:
                config.write_private(self.path, after)

    def _load(self) -> dict:
        empty = {"rates": quoting.Rates(), "orders": {}, "next": 1}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            orders = {item["id"]: checked(Order(**item)) for item in data["orders"]}
            return {"rates": quoting.Rates(**data["rates"]), "orders": orders,
                    "next": int(data["next"])}
        except FileNotFoundError:
            return empty
        except (ValueError, KeyError, TypeError, AttributeError):
            # Kept for the user to look at, never overwritten.
            os.replace(self.path, self.path.with_name(f"business.json.damaged-{uuid.uuid4().hex}"))
            return empty

    def orders(self) -> list[Order]:
        """Unfinished orders first, the earliest due at the top."""
        with self._edit() as data:
            found = list(data["orders"].values())
        return sorted(found, key=lambda o: (o.status not in _OPEN, o.due or "9999", o.number))

    def save(self, order: Order) -> Order:
        """Add an order (one without an id) or replace a saved one."""
        order = checked(order)
        with self._edit() as data:
            if not order.id:
                order = replace(order, id=uuid.uuid4().hex[:8], number=data["next"],
                                created=datetime.date.today().isoformat())
                data["next"] += 1
            elif order.id not in data["orders"]:
                raise OrderError("that order no longer exists")
            data["orders"][order.id] = order
        return order

    def remove(self, order_id: str) -> None:
        with self._edit() as data:
            data["orders"].pop(order_id, None)

    def rates(self) -> quoting.Rates:
        with self._edit() as data:
            return data["rates"]

    def set_rates(self, rates: quoting.Rates) -> None:
        with self._edit() as data:
            data["rates"] = rates


def _encode(data: dict) -> str:
    return json.dumps({
        "version": 1,
        "rates": asdict(data["rates"]),
        "orders": [asdict(order) for order in data["orders"].values()],
        "next": data["next"],
    }, indent=1, ensure_ascii=False)


def export_csv(orders: list[Order], path: Path) -> None:
    columns = [*Order.__dataclass_fields__, "balance"]
    columns.remove("id")
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        for order in orders:
            writer.writerow([_cell(getattr(order, column)) for column in columns])


def _cell(value: object) -> object:
    """A spreadsheet runs text starting like a formula, so such text is quoted."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


