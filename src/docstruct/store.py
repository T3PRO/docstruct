"""Documents, their state and every change, in one SQLite file."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .extract import Result
from .invoice import Invoice, Problem, check
from .read import Line

SCHEMA = """
CREATE TABLE IF NOT EXISTS document (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, added TEXT NOT NULL,
  data BLOB NOT NULL, state TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
  lines TEXT NOT NULL DEFAULT '[]', invoice TEXT NOT NULL DEFAULT '{}',
  problems TEXT NOT NULL DEFAULT '[]', places TEXT NOT NULL DEFAULT '{}',
  supplier TEXT NOT NULL DEFAULT '', number TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS document_number ON document (number, supplier);
CREATE TABLE IF NOT EXISTS change (
  document_id INTEGER NOT NULL REFERENCES document, at TEXT NOT NULL, actor TEXT NOT NULL,
  field TEXT NOT NULL, old TEXT NOT NULL, new TEXT NOT NULL
);
"""


class NotReady(ValueError):
    """The document is in a state in which this is not possible."""


class StillWrong(ValueError):
    def __init__(self, problems: list[Problem]) -> None:
        super().__init__("; ".join(f"{p.field} {p.text}" for p in problems))
        self.problems = problems


@dataclass(frozen=True)
class Document:
    id: int
    name: str
    added: str
    state: str
    """reading, review, accepted, rejected or failed"""
    note: str
    lines: list[dict[str, Any]]
    invoice: dict[str, Any]
    problems: list[dict[str, str]]
    places: dict[str, int]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _flat(invoice: dict[str, Any]) -> dict[str, str]:
    fields = {k: str(v) for k, v in invoice.items() if k != "items" and v is not None}
    for n, item in enumerate(invoice.get("items", [])):
        fields |= {f"items.{n}.{k}": str(v) for k, v in item.items() if v is not None}
    return fields


class Store:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._lock = threading.RLock()
        with self._write() as db:
            # A crash while reading must not leave a document that waits forever.
            db.execute(
                "UPDATE document SET state = 'failed', note = 'stopped while reading'"
                " WHERE state = 'reading'"
            )

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield self._db

    def add(self, name: str, data: bytes) -> tuple[int, bool]:
        """The id, and whether the file is new. The same file is never read twice."""
        key = hashlib.sha256(data).hexdigest()
        with self._write() as db:
            row = db.execute("SELECT id, state FROM document WHERE hash = ?", (key,)).fetchone()
            if row and row["state"] != "failed":
                return int(row["id"]), False
            if row:
                db.execute("UPDATE document SET state='reading', note='' WHERE id=?", (row["id"],))
                return int(row["id"]), True
            done = db.execute(
                "INSERT INTO document (name, hash, added, data, state) VALUES (?,?,?,?,'reading')",
                (name[:200], key, _now(), data),
            )
            assert done.lastrowid
            return done.lastrowid, True

    def failed(self, id: int, note: str) -> None:
        with self._write() as db:
            db.execute("UPDATE document SET state='failed', note=? WHERE id=?", (note, id))

    def _same_invoice(self, id: int, invoice: Invoice) -> list[Problem]:
        row = self._db.execute(
            "SELECT id FROM document WHERE number = ? AND supplier = ? AND id <> ?"
            " AND number <> '' AND state IN ('accepted', 'review') ORDER BY id",
            (invoice.number, invoice.supplier.casefold(), id),
        ).fetchone()
        return [Problem("number", f"document {row['id']} is the same invoice")] if row else []

    def finish(self, id: int, lines: list[Line], result: Result) -> str:
        """Accept the invoice only if there is no problem at all."""
        with self._write() as db:
            problems = [*result.problems, *self._same_invoice(id, result.invoice)]
            state = "review" if problems else "accepted"
            db.execute(
                "UPDATE document SET state=?, lines=?, invoice=?, problems=?, places=?,"
                " supplier=?, number=? WHERE id=?",
                (
                    state,
                    json.dumps([asdict(line) for line in lines]),
                    result.invoice.model_dump_json(),
                    json.dumps([asdict(problem) for problem in problems]),
                    json.dumps(result.where),
                    result.invoice.supplier.casefold(),
                    result.invoice.number,
                    id,
                ),
            )
        return state

    def review(self, id: int, actor: str, invoice: Invoice, note: str = "") -> None:
        """A person accepts the invoice. Rules that are still broken need a note."""
        with self._write() as db:
            old = self.get(id)
            if old.state != "review":
                raise NotReady(f"document {id} is {old.state}")
            problems = [*check(invoice), *self._same_invoice(id, invoice)]
            if problems and not note.strip():
                raise StillWrong(problems)
            new = invoice.model_dump(mode="json")
            before, after = _flat(old.invoice), _flat(new)
            for field in sorted(before.keys() | after.keys()):
                a, b = before.get(field, ""), after.get(field, "")
                if a != b:
                    row = (id, _now(), actor, field, a, b)
                    db.execute("INSERT INTO change VALUES (?,?,?,?,?,?)", row)
            end = (id, _now(), actor, "state", "review", "accepted")
            db.execute("INSERT INTO change VALUES (?,?,?,?,?,?)", end)
            db.execute(
                "UPDATE document SET state='accepted', invoice=?, problems=?, note=?, supplier=?,"
                " number=? WHERE id=?",
                (
                    json.dumps(new),
                    json.dumps([asdict(problem) for problem in problems]),
                    note,
                    invoice.supplier.casefold(),
                    invoice.number,
                    id,
                ),
            )

    def reject(self, id: int, actor: str, note: str) -> None:
        with self._write() as db:
            old = self.get(id)
            if old.state != "review":
                raise NotReady(f"document {id} is {old.state}")
            db.execute("UPDATE document SET state='rejected', note=? WHERE id=?", (note, id))
            end = (id, _now(), actor, "state", "review", "rejected")
            db.execute("INSERT INTO change VALUES (?,?,?,?,?,?)", end)

    def get(self, id: int) -> Document:
        with self._lock:
            row = self._db.execute("SELECT * FROM document WHERE id = ?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        parsed = {key: json.loads(row[key]) for key in ("lines", "invoice", "problems", "places")}
        return Document(row["id"], row["name"], row["added"], row["state"], row["note"], **parsed)

    def file(self, id: int) -> bytes:
        with self._lock:
            row = self._db.execute("SELECT data FROM document WHERE id = ?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        return bytes(row["data"])

    def overview(self, state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """What needs a person comes first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, name, added, state, note, json_extract(invoice, '$.supplier') supplier,"
                " number, json_extract(invoice, '$.total') total,"
                " json_extract(invoice, '$.currency')"
                " currency, json_array_length(problems) problems"
                " FROM document WHERE ? IS NULL OR state = ?"
                " ORDER BY state <> 'review', state <> 'reading', id DESC LIMIT ?",
                (state, state, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def changes(self, id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT at, actor, field, old, new FROM change WHERE document_id=? ORDER BY rowid",
                (id,),
            ).fetchall()
        return [dict(row) for row in rows]
