"""Gets lines of text out of a PDF or a picture."""

from __future__ import annotations

import csv
import io
import itertools
import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass

import pdfplumber

MAX_PAGES = 10
DPI = 200
SURE = 60
"""Tesseract gives each word 0 to 100. Below this, a person should look."""


class Unreadable(ValueError):
    """The file cannot be used. The text is meant for the user."""


@dataclass(frozen=True)
class Word:
    text: str
    left: float
    right: float
    top: float
    bottom: float
    sure: float = 100


@dataclass(frozen=True)
class Line:
    page: int
    text: str
    unsure: tuple[str, ...] = ()
    """Words that the text recognition was not sure about."""


def _rows(words: Iterable[Word], page: int) -> list[Line]:
    """Words at the same height are one line, also when they are in different columns."""
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.top + w.bottom) / 2):
        middle = (word.top + word.bottom) / 2
        if rows and rows[-1][0].top <= middle <= rows[-1][0].bottom:
            rows[-1].append(word)
        else:
            rows.append([word])
    lines = []
    for row in rows:
        row.sort(key=lambda w: w.left)
        text = row[0].text
        for before, word in itertools.pairwise(row):
            wide = word.left - before.right > (word.bottom - word.top)
            text += ("   " if wide else " ") + word.text
        lines.append(Line(page, text, tuple(w.text for w in row if w.sure < SURE)))
    return lines


def _recognize(picture: bytes, page: int) -> list[Line]:
    if shutil.which("tesseract") is None:
        raise Unreadable("this is a scan, and tesseract is not installed")
    done = subprocess.run(
        ["tesseract", "stdin", "stdout", "--dpi", str(DPI), "--psm", "6", "tsv"],
        input=picture,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if done.returncode:
        raise Unreadable("the picture could not be read")
    table = csv.DictReader(
        io.StringIO(done.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    words = []
    for row in table:
        if (row["text"] or "").strip() and float(row["conf"]) >= 0:
            left, top = float(row["left"]), float(row["top"])
            right, bottom = left + float(row["width"]), top + float(row["height"])
            words.append(Word(row["text"].strip(), left, right, top, bottom, float(row["conf"])))
    return _rows(words, page)


def _pdf(data: bytes) -> list[Line]:
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as error:  # pdfminer has many error types
        raise Unreadable("the PDF is damaged or has a password") from error
    lines: list[Line] = []
    with pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise Unreadable(f"more than {MAX_PAGES} pages")
        for number, page in enumerate(pdf.pages, 1):
            words = [
                Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"])
                for w in page.extract_words(use_text_flow=False)
            ]
            if len(words) >= 5:
                lines += _rows(words, number)
            else:
                picture = io.BytesIO()
                page.to_image(resolution=DPI).original.convert("L").save(picture, "PNG")
                lines += _recognize(picture.getvalue(), number)
    return lines


def read(data: bytes) -> list[Line]:
    """The file type comes from the content, because names can be wrong."""
    if data.startswith(b"%PDF-"):
        lines = _pdf(data)
    elif data.startswith((b"\x89PNG\r\n", b"\xff\xd8\xff")):
        lines = _recognize(data, 1)
    else:
        raise Unreadable("only PDF, PNG and JPEG files work")
    if not lines:
        raise Unreadable("there is no text in this file")
    return lines
