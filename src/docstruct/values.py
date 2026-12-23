"""Turns text from an invoice into numbers and dates. No model is involved here."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

MONTHS = {
    name: number
    for number, names in enumerate(
        "jan january januar|feb february februar|mar march mär märz mrz|apr april|may mai|"
        "jun june juni|jul july juli|aug august|sep sept september|oct october okt oktober|"
        "nov november|dec december dez dezember".split("|"),
        1,
    )
    for name in names.split()
}
SIGNS = {"€": "EUR", "$": "USD", "£": "GBP", "₹": "INR", "¥": "JPY"}


def decimal_mark(texts: Iterable[str]) -> str:
    """Is it 1,234.50 or 1.234,50? All amounts of one invoice are written in the same way."""
    votes: Counter[str] = Counter()
    for text in texts:
        marks = re.findall(r"[.,]", text)
        end = re.search(r"([.,])(\d+)\D*$", text)
        if end and (len(end[2]) != 3 or len(set(marks)) == 2):
            votes[end[1]] += 1
    return "," if votes[","] > votes["."] else "."


def amount(text: str, mark: str = ".") -> Decimal | None:
    digits = re.sub(r"[^\d.,-]", "", text).strip(".,")
    if not re.search(r"\d", digits):
        return None
    negative = "-" in digits or (text.strip().startswith("(") and text.strip().endswith(")"))
    digits = digits.replace("-", "").replace("." if mark == "," else ",", "").replace(mark, ".")
    if digits.count(".") > 1:
        return None
    return -Decimal(digits) if negative else Decimal(digits)


def currency(text: str) -> str:
    for sign, code in SIGNS.items():
        if sign in text:
            return code
    found = re.search(r"\b[A-Z]{3}\b", text.upper())
    return found[0] if found else ""


def _parts(text: str) -> tuple[int, int, int, str] | None:
    """First number, second number, year, and the sign between them ("" when it is clear)."""
    if found := re.search(r"\b(\d{4})-(\d\d?)-(\d\d?)\b", text):
        return int(found[3]), int(found[2]), int(found[1]), ""
    if found := re.search(r"\b(\d\d?)([./-])(\d\d?)\2(\d{4}|\d\d)\b", text):
        year = int(found[4]) + (2000 if len(found[4]) == 2 else 0)
        return int(found[1]), int(found[3]), year, "" if found[2] == "." else found[2]
    words = re.findall(r"[^\W\d_]+|\d+", text.lower())
    month = next((MONTHS[word] for word in words if word in MONTHS), None)
    numbers = [int(word) for word in words if word.isdigit()]
    if month and len(numbers) == 2:
        day, year = sorted(numbers)
        return day, month, year + (2000 if year < 100 else 0), ""
    return None


def dates(texts: list[str]) -> tuple[list[date | None], bool]:
    """The dates, and whether they are certain. 03/04/2027 can be two different days."""
    parts = [_parts(text) for text in texts]
    open_ones = [part for part in parts if part and part[3]]
    month_first = any(second > 12 for _, second, _, _ in open_ones)
    day_first = any(first > 12 for first, _, _, _ in open_ones)
    clear = month_first != day_first or all(a == b for a, b, _, _ in open_ones)
    found: list[date | None] = []
    for part in parts:
        if part is None:
            found.append(None)
            continue
        first, second, year, sign = part
        day, month = (second, first) if sign and month_first else (first, second)
        try:
            found.append(date(year, month, day))
        except ValueError:
            found.append(None)
    return found, clear
