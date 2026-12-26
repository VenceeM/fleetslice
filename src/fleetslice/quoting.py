"""The selling price of a job, and the quote a customer is given."""

import html
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Rates:
    """The business's own figures. The defaults are placeholders to be replaced."""

    currency: str = "₱"
    business: str = ""  # name printed on quotes
    per_kg: float = 700.0  # filament
    per_kwh: float = 12.0
    watts: float = 150.0  # average draw while printing
    machine_per_hour: float = 15.0  # wear, nozzles, plates, paying off the printer
    labor_per_hour: float = 100.0
    setup_minutes: float = 15.0  # once per order
    minutes_per_item: float = 3.0  # removing, cleaning, packing
    failure_percent: float = 10.0  # allowance for failed prints
    markup_percent: float = 50.0
    minimum_price: float = 0.0  # for the whole order
    round_to: float = 5.0  # the price of one item is rounded up to this


@dataclass(frozen=True)
class Quote:
    quantity: int
    filament: float
    electricity: float
    machine: float
    failures: float
    labor: float
    unit_price: float
    total: float

    @property
    def cost(self) -> float:
        return self.filament + self.electricity + self.machine + self.failures + self.labor

    @property
    def profit(self) -> float:
        return self.total - self.cost


def price(quantity: int, grams: float, hours: float, rates: Rates) -> Quote:
    """Price an order. grams and hours are for all the items together."""
    if quantity < 1 or grams < 0 or hours < 0:
        raise ValueError("quantity must be at least 1, and grams and hours not negative")
    filament = grams / 1000 * rates.per_kg
    electricity = hours * rates.watts / 1000 * rates.per_kwh
    machine = hours * rates.machine_per_hour
    failures = (filament + electricity + machine) * rates.failure_percent / 100
    minutes = rates.setup_minutes + rates.minutes_per_item * quantity
    labor = minutes / 60 * rates.labor_per_hour
    cost = filament + electricity + machine + failures + labor
    wanted = max(cost * (1 + rates.markup_percent / 100), rates.minimum_price)
    unit = wanted / quantity
    step = rates.round_to if rates.round_to > 0 else 0.01
    unit = round(math.ceil(unit / step - 1e-9) * step, 2)
    return Quote(quantity, filament, electricity, machine, failures, labor, unit,
                 round(unit * quantity, 2))


def customer_html(
    quote: Quote, rates: Rates, customer: str, item: str, date: str, notes: str = ""
) -> str:
    """The quote as the customer sees it: no costs or markup."""
    money = lambda value: f"{html.escape(rates.currency)}{value:,.2f}"  # noqa: E731
    title = html.escape(rates.business or "Quotation")
    extra = f"<p>{html.escape(notes)}</p>" if notes else ""
    return (
        f"<h1>{title}</h1><p>Date: {html.escape(date)}<br>For: {html.escape(customer)}</p>"
        "<table width='100%' cellpadding='6' border='1' cellspacing='0'>"
        "<tr><th align='left'>Item</th><th>Qty</th><th>Price each</th><th>Amount</th></tr>"
        f"<tr><td>{html.escape(item)}</td><td align='center'>{quote.quantity}</td>"
        f"<td align='right'>{money(quote.unit_price)}</td>"
        f"<td align='right'>{money(quote.total)}</td></tr></table>"
        f"<h2 align='right'>Total: {money(quote.total)}</h2>{extra}"
    )
