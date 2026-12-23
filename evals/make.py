# ruff: noqa: E501
"""Draws invoices of invented companies as PDF files, with the right answers."""

from __future__ import annotations

import io
import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pdfplumber
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from docstruct import Invoice, Item

COMPANIES = ["Nordlicht Papier GmbH", "Cedar & Finch Ltd", "Blue Kettle Supplies", "Atelier Morgenrot", "Pine Street Tools Inc"]  # fmt: skip
GOODS = ["Copy paper A4, box", "Desk lamp, black", "Office chair", "Whiteboard 90 x 60", "Coffee beans 1 kg", "Repair of printer", "Cable USB-C 2 m", "Window cleaning"]  # fmt: skip
MONTHS = (
    "January February March April May June July August September October November December".split()
)


def iban(rng: random.Random) -> str:
    account = "00000000" + "".join(rng.choices("0123456789", k=10))
    digits = 98 - int(account + "131400") % 97
    return f"DE{digits:02}{account}"


def facts(rng: random.Random, style: str) -> Invoice:
    items = []
    for name in rng.sample(GOODS, rng.randint(2, 4)):
        quantity, price = Decimal(rng.randint(1, 12)), Decimal(rng.randint(250, 45000)) / 100
        items.append(
            Item(description=name, quantity=quantity, unit_price=price, amount=quantity * price)
        )
    subtotal = sum((item.amount or Decimal(0) for item in items), Decimal(0))
    rate = Decimal({"german": 19, "british": 20, "american": 8}[style])
    tax = (subtotal * rate / 100).quantize(Decimal("0.01"))
    day = date(2027, rng.randint(1, 12), rng.randint(13, 28))
    return Invoice(
        supplier=rng.choice(COMPANIES), number=f"{rng.choice(['INV', 'R', '2027'])}-{rng.randint(1000, 99999)}",
        date=day, due_date=day + timedelta(days=30),
        currency={"german": "EUR", "british": "GBP", "american": "USD"}[style],
        items=items, subtotal=subtotal, tax_rate=rate, tax=tax, total=subtotal + tax,
        iban=iban(rng) if style == "german" else "",
    )  # fmt: skip


def money(value: Decimal | None, style: str) -> str:
    text = f"{value:,.2f}"
    if style == "german":
        return text.translate(str.maketrans(",.", ".,")) + " €"
    return ("£" if style == "british" else "$") + text


def day(value: date | None, style: str) -> str:
    assert value
    if style == "american":
        return f"{MONTHS[value.month - 1]} {value.day}, {value.year}"
    return value.strftime("%d.%m.%Y" if style == "german" else "%d/%m/%Y")


WORDS: dict[str, dict[str, str]] = {
    "german": {"title": "Rechnung", "number": "Rechnungsnummer:", "date": "Rechnungsdatum:", "due": "Zahlbar bis:", "order": "Kundennummer:", "to": "An", "items": "Bezeichnung|Menge|Einzelpreis|Betrag", "subtotal": "Zwischensumme", "tax": "MwSt.", "total": "Gesamtbetrag"},
    "british": {"title": "INVOICE", "number": "Invoice no.", "date": "Date", "due": "Payment due", "order": "Your order no.", "to": "Bill to", "items": "Description|Qty|Unit price|Amount", "subtotal": "Net", "tax": "VAT", "total": "Total due"},
    "american": {"title": "Invoice", "number": "Invoice #", "date": "Issued", "due": "Due by", "order": "PO number", "to": "Customer", "items": "Item|Quantity|Rate|Total", "subtotal": "Subtotal", "tax": "Sales tax", "total": "Amount due"},
}  # fmt: skip


def draw(
    invoice: Invoice, style: str, rng: random.Random, printed_total: Decimal | None = None
) -> bytes:
    words, data = WORDS[style], io.BytesIO()
    page = Canvas(data, pagesize=A4, invariant=True)
    right = style == "british"
    page.setFont("Helvetica-Bold", 15)
    page.drawString(330 if right else 50, 790, invoice.supplier)
    page.setFont("Helvetica", 9)
    page.drawString(330 if right else 50, 776, f"{rng.randint(1, 99)} Example Street, Sampletown")
    page.setFont("Helvetica-Bold", 20)
    page.drawString(50, 730, words["title"])
    page.setFont("Helvetica", 10)
    page.drawString(50, 700, words["to"])
    page.drawString(50, 686, "Harbour School")
    page.drawString(50, 672, "4 Quay Road, Sampletown")
    rows = [("order", f"{rng.randint(10000, 99999)}"), ("number", invoice.number),
            ("date", day(invoice.date, style)), ("due", day(invoice.due_date, style))]  # fmt: skip
    for n, (name, value) in enumerate(rows):
        page.drawString(330, 700 - 14 * n, words[name])
        page.drawString(440, 700 - 14 * n, value)
    y = 610
    heads = words["items"].split("|")
    page.setFont("Helvetica-Bold", 10)
    page.drawString(50, y, heads[0])
    for x, head in zip((340, 430, 540), heads[1:], strict=True):
        page.drawRightString(x, y, head)
    page.setFont("Helvetica", 10)
    for item in invoice.items:
        y -= 20
        page.drawString(50, y, item.description)
        page.drawRightString(340, y, str(item.quantity))
        page.drawRightString(430, y, money(item.unit_price, style))
        page.drawRightString(540, y, money(item.amount, style))
    total = invoice.total if printed_total is None else printed_total
    y -= 14
    for name, value in (("subtotal", invoice.subtotal), ("tax", invoice.tax), ("total", total)):
        y -= 18
        label = f"{words[name]} {invoice.tax_rate}%" if name == "tax" else words[name]
        page.drawString(340, y, label)
        page.drawRightString(540, y, money(value, style))
    if invoice.iban:
        page.drawString(
            50, 80, "IBAN " + " ".join(invoice.iban[n : n + 4] for n in range(0, 22, 4))
        )
    page.save()
    return data.getvalue()


def scan(pdf: bytes, rng: random.Random) -> bytes:
    """Like a photocopy: grey, a little turned, not sharp, with dirt."""
    with pdfplumber.open(io.BytesIO(pdf)) as file:
        picture = file.pages[0].to_image(resolution=170).original.convert("L")
    picture = picture.rotate(
        rng.uniform(-0.6, 0.6), fillcolor=255, resample=Image.Resampling.BICUBIC
    )
    picture = picture.filter(ImageFilter.GaussianBlur(0.8))
    noise = Image.effect_noise(picture.size, 60).convert("L")
    picture = Image.blend(picture, noise, 0.14)
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def cases(seed: int = 100) -> list[tuple[str, bytes, Invoice, bool]]:
    """Name, file, right answer, and whether the paper itself is wrong."""
    made: list[tuple[str, bytes, Invoice, bool]] = []
    plan: list[tuple[str, str]] = [(s, "clean") for s in WORDS for _ in range(3)]
    plan += [("british", "scan"), ("american", "scan"), ("german", "scan")]
    plan += [("american", "wrong total"), ("german", "wrong total")]
    for n, (style, kind) in enumerate(plan):
        rng: Any = random.Random(seed + n)
        invoice = facts(rng, style)
        if kind == "wrong total":
            assert invoice.total
            wrong = invoice.total + 90
            data = draw(invoice, style, rng, wrong)
            invoice = invoice.model_copy(update={"total": wrong})
        else:
            data = draw(invoice, style, rng)
        if kind == "scan":
            data = scan(data, rng)
        made.append((f"{n + 1:02} {style} {kind}", data, invoice, kind == "wrong total"))
    return made
