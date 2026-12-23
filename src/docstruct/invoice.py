"""The invoice, and rules that every correct invoice keeps."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

CENT = Decimal("0.01")


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supplier: str = ""
    number: str = ""
    date: datetime.date | None = None
    due_date: datetime.date | None = None
    currency: str = ""
    items: list[Item] = []
    subtotal: Decimal | None = None
    tax_rate: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    iban: str = ""


@dataclass(frozen=True, order=True)
class Problem:
    field: str
    """Such as "total" or "items.2.amount". The first item is 0."""
    text: str


def iban_is_good(iban: str) -> bool:
    text = iban.replace(" ", "").upper()
    if not (15 <= len(text) <= 34 and text.isalnum() and text.isascii()):
        return False
    return int("".join(str(int(c, 36)) for c in text[4:] + text[:4])) % 97 == 1


def check(invoice: Invoice) -> list[Problem]:
    """Problems that can be seen without the document."""
    found = []

    def bad(field: str, text: str) -> None:
        found.append(Problem(field, text))

    for field in ("supplier", "number", "date", "currency", "total"):
        if not getattr(invoice, field):
            bad(field, "is missing")
    if not invoice.items:
        bad("items", "there are no items")
    if invoice.currency and not (len(invoice.currency) == 3 and invoice.currency.isalpha()):
        bad("currency", "is not a code such as EUR")
    if invoice.date and invoice.due_date and invoice.due_date < invoice.date:
        bad("due_date", "is before the invoice date")
    if invoice.iban and not iban_is_good(invoice.iban):
        bad("iban", "has a wrong check digit")

    for n, item in enumerate(invoice.items):
        if item.amount is None:
            bad(f"items.{n}.amount", "is missing")
        elif item.quantity is not None and item.unit_price is not None:
            right = item.quantity * item.unit_price
            if abs(right - item.amount) > CENT:
                bad(f"items.{n}.amount", f"{item.quantity} x {item.unit_price} is {right:.2f}")
    amounts = [item.amount for item in invoice.items if item.amount is not None]
    # Without a line for the subtotal, the items must lead to the total.
    before_tax = invoice.subtotal
    if before_tax is None and invoice.total is not None:
        before_tax = invoice.total - (invoice.tax or 0)
    if amounts and before_tax is not None and abs(sum(amounts) - before_tax) > CENT:
        name = "total" if invoice.subtotal is None else "subtotal"
        bad(name, f"the items add up to {sum(amounts):.2f}")
    if invoice.subtotal is not None and invoice.total is not None:
        right = invoice.subtotal + (invoice.tax or 0)
        if abs(right - invoice.total) > CENT:
            bad("total", f"subtotal and tax add up to {right:.2f}")
    if invoice.tax_rate is not None and invoice.tax is not None and before_tax is not None:
        right = before_tax * invoice.tax_rate / 100
        # Some companies round the tax of each item.
        if abs(right - invoice.tax) > CENT * max(2, len(amounts)):
            bad("tax", f"{invoice.tax_rate}% of {before_tax} is {right:.2f}")
    return found
