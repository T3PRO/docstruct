"""Command line: read one file, or start the server."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from .extract import extract
from .models import ModelError, make_model
from .read import Unreadable, read


def main(argv: Sequence[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--provider", choices=["ollama", "claude"], default="ollama")
    common.add_argument("--model")
    parser = argparse.ArgumentParser(prog="docstruct", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("read", parents=[common], help="print one invoice as JSON")
    one.add_argument("file", type=Path)
    serve = commands.add_parser("serve", parents=[common], help="start the review page")
    serve.add_argument("--db", default="docstruct.db")
    serve.add_argument("--port", type=int, default=8006)
    args = parser.parse_args(argv)
    try:
        model = make_model(args.provider, args.model)
        if args.command == "read":
            result = extract(read(args.file.read_bytes()), model)
            problems = [asdict(problem) for problem in result.problems]
            invoice = result.invoice.model_dump(mode="json")
            print(
                json.dumps({"invoice": invoice, "problems": problems}, indent=2, ensure_ascii=False)
            )
            return int(bool(problems))
        import uvicorn

        from .api import create_app
        from .store import Store

        app = create_app(Store(args.db), model, os.environ.get("DOCSTRUCT_TOKEN", ""))
        uvicorn.run(app, host="127.0.0.1", port=args.port)
    except (OSError, ValueError, Unreadable, ModelError) as error:
        print(f"docstruct: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
