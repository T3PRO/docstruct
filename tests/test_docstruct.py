import json
import random
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from make import cases, day, draw, facts, money

from docstruct import Invoice, Item, Line, Problem, check, extract, read
from docstruct.api import _cell, create_app
from docstruct.cli import main
from docstruct.extract import Copied, find_iban
from docstruct.models import ModelError
from docstruct.read import Unreadable
from docstruct.store import NotReady, StillWrong, Store
from docstruct.values import amount, currency, dates, decimal_mark

TOKEN = "a-long-enough-token"


def perfect(invoice: Invoice, style: str) -> dict[str, Any]:
    """What a model without mistakes would copy."""
    return {
        "supplier": invoice.supplier,
        "number": invoice.number,
        "date": day(invoice.date, style),
        "due_date": day(invoice.due_date, style),
        "currency": "",
        "items": [
            {
                "description": item.description,
                "quantity": str(item.quantity),
                "unit_price": money(item.unit_price, style),
                "amount": money(item.amount, style),
            }
            for item in invoice.items
        ],
        "subtotal": money(invoice.subtotal, style),
        "tax_rate": f"{invoice.tax_rate}%",
        "tax": money(invoice.tax, style),
        "total": money(invoice.total, style),
    }


class Fake:
    """Gives the replies one after the other, and the last one forever."""

    name = "fake"

    def __init__(self, *replies: dict[str, Any] | Exception) -> None:
        self.replies = list(replies)
        self.seen: list[str] = []

    def fill(self, system: str, text: str, schema: dict[str, Any]) -> str:
        self.seen.append(text)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)


CASES = {name: (data, truth, wrong) for name, data, truth, wrong in cases()}


@pytest.mark.parametrize("name", [name for name in CASES if "scan" not in name])
def test_correct_copies_become_correct_invoices(name: str) -> None:
    data, truth, wrong = CASES[name]
    result = extract(read(data), Fake(perfect(truth, name.split()[1])))
    assert result.invoice == truth
    assert [p.field for p in result.problems] == (["total"] if wrong else [])
    assert "iban" in result.where or not truth.iban


def sample(style: str = "british") -> tuple[list[Line], dict[str, Any], Invoice]:
    truth = facts(random.Random(5), style)
    return read(draw(truth, style, random.Random(5))), perfect(truth, style), truth


CHANGES: list[tuple[Callable[[dict[str, Any]], Any], str, str]] = [
    (lambda c: c.update(total="£9,999.99"), "total", "is not in the document"),
    (lambda c: c.update(supplier="Someone Else Ltd"), "supplier", "is not in the document"),
    (lambda c: c.update(number=""), "number", "is missing"),
    (lambda c: c.update(total=c["subtotal"]), "total", "subtotal and tax add up to"),
    (lambda c: c.update(tax="soon"), "tax", "is not a number"),
    (lambda c: c.update(due_date="next week"), "due_date", "is not a date"),
    (lambda c: c["items"].pop(), "subtotal", "the items add up to"),
    (lambda c: c["items"][0].update(quantity="7"), "items.0.amount", "7 x "),
    (lambda c: c["items"][1].update(description="Gold bar"), "items.1.description", "'Gold bar'"),
    (lambda c: c.update(items=[]), "items", "there are no items"),
]


@pytest.mark.parametrize(("change", "field", "text"), CHANGES)
def test_mistakes_of_the_model_are_seen(change: Any, field: str, text: str) -> None:
    lines, copied, _ = sample()
    change(copied)
    result = extract(lines, Fake(copied))
    assert any(p.field == field and text in p.text for p in result.problems), result.problems


def test_the_order_number_is_not_the_invoice_number() -> None:
    lines, copied, _ = sample()
    order = next(line.text.split()[-1] for line in lines if "order no." in line.text)
    result = extract(lines, Fake({**copied, "number": order}))
    assert result.problems == (Problem("number", "there is no word like 'invoice' next to it"),)


@pytest.mark.parametrize(
    ("text", "iban", "problem"),
    [
        ("IBAN DE89 3704 0044 0532 0130 00", "DE89370400440532013000", ""),
        ("IBAN: DE89370400440532013000 BIC COBADEFF", "DE89370400440532013000", ""),
        ("Pay to DE89 3704 0044 0532 0130 00 BIC", "DE89370400440532013000", ""),
        ("IBAN DE89 3704 0044 0532 0130 01", "DE89370400440532013001", ""),
        ("Order AB12 3456 7890 1234 567", "", ""),
        ("IBAN on request", "", "the number could not be read"),
        ("Thank you", "", ""),
    ],
)
def test_code_finds_the_iban(text: str, iban: str, problem: str) -> None:
    found, _, problems = find_iban([Line(1, "Invoice"), Line(1, text)])
    assert found == iban
    assert [p.text for p in problems] == ([problem] if problem else [])


def test_a_part_of_a_number_is_no_proof() -> None:
    lines, copied, truth = sample()
    assert truth.total
    part = money(truth.total, "british")[1:-1]
    result = extract(lines, Fake({**copied, "total": part}))
    assert any("not in the document" in p.text for p in result.problems)


def test_the_second_try_is_used_only_if_it_is_better() -> None:
    lines, copied, truth = sample()
    bad = {**copied, "total": copied["subtotal"]}
    model = Fake(bad, copied)
    result = extract(lines, model)
    assert (result.invoice, result.problems) == (truth, ())
    assert "- total: subtotal and tax add up to" in model.seen[1]
    worse = {**bad, "number": "", "supplier": ""}
    assert extract(lines, Fake(bad, worse)).invoice.number == truth.number


def test_scan() -> None:
    data, truth, _ = CASES["10 british scan"]
    lines = read(data)
    assert truth.number in " ".join(line.text for line in lines)
    data, truth, _ = CASES["12 german scan"]
    lines = read(data)
    unsure = [word for line in lines for word in line.unsure]
    assert unsure
    # The tax was read wrong, so a correct value has no proof and a person must look.
    result = extract(lines, Fake(perfect(truth, "german")))
    assert "tax" in {p.field for p in result.problems}


def test_a_pdf_that_is_a_picture(tmp_path: Path) -> None:
    from PIL import Image

    (tmp_path / "a.png").write_bytes(CASES["10 british scan"][0])
    Image.open(tmp_path / "a.png").save(tmp_path / "a.pdf", resolution=170)
    text = " ".join(line.text for line in read((tmp_path / "a.pdf").read_bytes()))
    assert "Cedar & Finch Ltd" in text


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.4 broken", b"\x89PNG\r\n broken"])
def test_files_that_cannot_be_read(data: bytes) -> None:
    with pytest.raises(Unreadable):
        read(data)


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["1,234.50"], ["1234.50"]),
        (["1.234,50 €", "7"], ["1234.50", "7"]),
        (["1.234", "12,50"], ["1234", "12.50"]),
        (["1,234", "$12.50"], ["1234", "12.50"]),
        (["1.234.567,00"], ["1234567.00"]),
        (["1 234,50"], ["1234.50"]),
        (["(12.00)", "-3.10"], ["-12.00", "-3.10"]),
        (["free", "1.2.3"], [None, None]),
    ],
)
def test_amounts(texts: list[str], expected: list[str | None]) -> None:
    mark = decimal_mark(texts)
    assert [amount(t, mark) for t in texts] == [None if e is None else Decimal(e) for e in expected]


@pytest.mark.parametrize(
    ("texts", "expected", "clear"),
    [
        (["2027-04-03"], "2027-04-03", True),
        (["3.4.2027"], "2027-04-03", True),
        (["3 April 2027"], "2027-04-03", True),
        (["April 3, 2027"], "2027-04-03", True),
        (["3. März 27"], "2027-03-03", True),
        (["03/04/2027"], "2027-04-03", False),
        (["03/04/2027", "25/04/2027"], "2027-04-03", True),
        (["03/04/2027", "04/25/2027"], "2027-03-04", True),
        (["04/04/2027"], "2027-04-04", True),
        (["31.02.2027"], None, True),
        (["soon"], None, True),
    ],
)
def test_dates(texts: list[str], expected: str | None, clear: bool) -> None:
    found, certain = dates(texts)
    assert found[0] == (date.fromisoformat(expected) if expected else None)
    assert certain == clear


def test_currency() -> None:
    assert [currency(t) for t in ("12 €", "$5", "CHF 20", "20")] == ["EUR", "USD", "CHF", ""]


def test_rules() -> None:
    item = Item(
        description="x", quantity=Decimal(3), unit_price=Decimal("3.33"), amount=Decimal(10)
    )
    good = Invoice(
        supplier="A",
        number="1",
        date=date(2027, 1, 2),
        currency="EUR",
        total=Decimal(10),
        items=[item],
    )
    assert check(good) == []

    def fields(**changes: Any) -> list[str]:
        return [p.field for p in check(good.model_copy(update=changes))]

    assert fields(due_date=date(2027, 1, 1)) == ["due_date"]
    assert fields(currency="Euro") == ["currency"]
    assert fields(total=Decimal(11)) == ["total"]
    assert fields(tax=Decimal(2), total=Decimal(12), tax_rate=Decimal(20)) == []
    assert fields(tax=Decimal(3), total=Decimal(13), tax_rate=Decimal(20)) == ["tax"]
    assert fields(iban="DE89 3704 0044 0532 0130 00") == []
    assert fields(iban="DE89 3704 0044 0532 0130 01") == ["iban"]
    assert fields(iban="nonsense") == ["iban"]


@pytest.fixture
def client() -> TestClient:
    _, copied, _ = sample()
    client = TestClient(create_app(Store(), Fake(copied), TOKEN))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def pdf(style: str = "british", printed: Decimal | None = None) -> bytes:
    return draw(facts(random.Random(5), style), style, random.Random(5), printed)


def upload(client: TestClient, data: bytes) -> dict[str, Any]:
    reply = client.post("/documents", files={"file": ("a.pdf", data)})
    assert reply.status_code == 202
    found: dict[str, Any] = reply.json()
    return found


def test_only_perfect_invoices_skip_the_review(client: TestClient) -> None:
    assert upload(client, pdf()) == {"id": 1, "new": True}
    assert client.get("/documents/1").json()["state"] == "accepted"
    assert upload(client, pdf()) == {"id": 1, "new": False}
    upload(client, pdf(printed=Decimal(1)))
    second = client.get("/documents/2").json()
    assert second["state"] == "review"
    texts = {p["text"] for p in second["problems"]}
    assert "document 1 is the same invoice" in texts
    assert any("is not in the document" in text for text in texts)
    assert [d["id"] for d in client.get("/documents").json()] == [2, 1]
    assert [d["id"] for d in client.get("/documents?state=accepted").json()] == [1]


def test_review(client: TestClient) -> None:
    upload(client, pdf(printed=Decimal(1)))
    invoice = client.get("/documents/1").json()["invoice"]
    changed = {**invoice, "total": "1.00"}
    reply = client.post("/documents/1/accept", json={"actor": "ada", "invoice": changed})
    assert reply.status_code == 422
    assert reply.json()["problems"][0]["field"] == "total"
    body = {"actor": "ada", "invoice": changed, "note": "Agreed on the phone"}
    assert client.post("/documents/1/accept", json=body).status_code == 200
    document = client.get("/documents/1").json()
    assert (document["state"], document["note"]) == ("accepted", "Agreed on the phone")
    fields = [(c["actor"], c["field"], c["new"]) for c in document["changes"]]
    assert fields == [("ada", "total", "1.00"), ("ada", "state", "accepted")]
    assert client.post("/documents/1/accept", json=body).status_code == 409
    assert "1.00" in client.get("/export.csv").text


def test_reject_and_errors(client: TestClient) -> None:
    upload(client, pdf(printed=Decimal(1)))
    assert client.post("/documents/1/reject", json={"actor": "a", "note": ""}).status_code == 422
    body = {"actor": "a", "note": "not ours"}
    assert client.post("/documents/1/reject", json=body).json() == {"state": "rejected"}
    assert client.post("/documents/1/reject", json=body).status_code == 409
    assert client.get("/documents/9").status_code == 404
    upload(client, b"not a pdf")
    failed = client.get("/documents/2").json()
    assert (failed["state"], failed["note"]) == ("failed", "only PDF, PNG and JPEG files work")
    assert upload(client, b"not a pdf") == {"id": 2, "new": True}
    big = client.post("/documents", files={"file": ("a.pdf", b"x" * 10_000_001)})
    assert big.status_code == 413
    assert "<script>" in client.get("/").text
    del client.headers["Authorization"]
    assert client.get("/documents").status_code == 401
    with pytest.raises(ValueError, match="16"):
        create_app(Store(), Fake({}), "short")


@pytest.mark.parametrize("error", [ModelError("offline"), RuntimeError("bug")])
def test_a_failed_model_leaves_a_visible_state(error: Exception) -> None:
    client = TestClient(create_app(Store(), Fake(error), TOKEN))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    upload(client, pdf())
    document = client.get("/documents/1").json()
    assert document["state"] == "failed"
    assert document["note"] in ("offline", "internal error, see the log")


def test_a_crash_while_reading(tmp_path: Path) -> None:
    id, _ = Store(tmp_path / "d.db").add("a.pdf", b"x")
    again = Store(tmp_path / "d.db")
    assert again.get(id).state == "failed"
    with pytest.raises(NotReady):
        again.review(id, "a", Invoice())
    with pytest.raises(NotReady):
        again.reject(id, "a", "x")


def test_store_says_what_is_wrong() -> None:
    assert "total is missing" in str(StillWrong([Problem("total", "is missing")]))


def test_cells_cannot_run_formulas() -> None:
    values = ["=1+1", "@a", "-12.50", "Ada", None]
    assert [_cell(v) for v in values] == ["'=1+1", "'@a", "-12.50", "Ada", ""]


def test_cli(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    lines, copied, truth = sample()
    assert Copied.model_validate(copied) and lines
    monkeypatch.setattr("docstruct.cli.make_model", lambda *_: Fake(copied))
    file = tmp_path / "a.pdf"
    file.write_bytes(pdf())
    assert main(["read", str(file)]) == 0
    assert json.loads(capsys.readouterr().out)["invoice"]["number"] == truth.number
    file.write_bytes(pdf(printed=Decimal(1)))
    assert main(["read", str(file)]) == 1
    assert main(["read", str(tmp_path / "none.pdf")]) == 2
    monkeypatch.delenv("DOCSTRUCT_TOKEN", raising=False)
    assert main(["serve", "--db", str(tmp_path / "x.db")]) == 2
