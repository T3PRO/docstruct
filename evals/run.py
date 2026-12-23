"""Reads 14 generated invoices. The important number: how many wrong ones were accepted?

uv run python evals/run.py
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from make import cases

from docstruct import Invoice, extract, read
from docstruct.models import ModelError, make_model


def flat(invoice: Invoice) -> dict[str, Any]:
    fields = {name: value for name, value in invoice if name != "items"}
    for n, item in enumerate(invoice.items):
        fields |= {f"items.{n}.{name}": value for name, value in item}
    return fields


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["ollama", "claude"], default="ollama")
    parser.add_argument("--model")
    parser.add_argument("--seed", type=int, default=500, help="other numbers make other invoices")
    parser.add_argument("--output", type=Path, default=Path("evals/results/model.json"))
    args = parser.parse_args()
    model = make_model(args.provider, args.model)
    rows = []
    for name, data, truth, paper_is_wrong in cases(args.seed):
        started = time.perf_counter()
        wrong: dict[str, str] = {}
        try:
            result = extract(read(data), model)
        except ModelError as error:
            rows.append({"case": name, "accepted": False, "wrong": {"": str(error)}})
            continue
        right, got = flat(truth), flat(result.invoice)
        for field in sorted(right.keys() | got.keys()):
            if right.get(field) != got.get(field):
                wrong[field] = f"{got.get(field)} instead of {right.get(field)}"
        rows.append(
            {
                "case": name,
                "accepted": not result.problems,
                "should_be_accepted": not paper_is_wrong,
                "fields": len(right),
                "wrong": wrong,
                "problems": [f"{p.field}: {p.text}" for p in result.problems],
                "seconds": round(time.perf_counter() - started, 1),
            }
        )
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    summary = {
        "model": model.name,
        "fields right": f"{sum(r['fields'] - len(r['wrong']) for r in rows if 'fields' in r)}"
        f" of {sum(r.get('fields', 0) for r in rows)}",
        "accepted": sum(r["accepted"] for r in rows),
        "accepted with a mistake": sum(
            r["accepted"] and bool(r["wrong"] or not r["should_be_accepted"]) for r in rows
        ),
        "sent to a person": sum(not r["accepted"] for r in rows),
    }
    print(json.dumps(summary, indent=1))
    args.output.write_text(
        json.dumps({**summary, "rows": rows}, indent=1, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    main()
