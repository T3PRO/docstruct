"""The HTTP API and the page for the review."""

from __future__ import annotations

import csv
import hmac
import io
import logging
import re
from dataclasses import asdict
from importlib.resources import files
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .extract import extract
from .invoice import Invoice
from .models import Model, ModelError
from .read import Unreadable, read
from .store import NotReady, StillWrong, Store

log = logging.getLogger("docstruct")
MAX_BYTES = 10_000_000


class Review(BaseModel):
    actor: str = Field(min_length=1, max_length=100)
    invoice: Invoice
    note: str = Field(default="", max_length=1000)


class Rejection(BaseModel):
    actor: str = Field(min_length=1, max_length=100)
    note: str = Field(min_length=1, max_length=1000)


def process(store: Store, model: Model, id: int) -> None:
    """Read one document. Every error ends in a state that a person can see."""
    try:
        lines = read(store.file(id))
        store.finish(id, lines, extract(lines, model))
    except (Unreadable, ModelError) as error:
        store.failed(id, str(error))
    except Exception:
        log.exception("document %s", id)
        store.failed(id, "internal error, see the log")


def _cell(value: Any) -> str:
    """Excel runs text that starts like a formula, and suppliers choose their own names."""
    text = "" if value is None else str(value)
    is_number = re.fullmatch(r"-?\d+(\.\d+)?", text)
    return "'" + text if text[:1] in tuple("=+-@\t\r") and not is_number else text


def create_app(store: Store, model: Model, token: str) -> FastAPI:
    if len(token) < 16:
        raise ValueError("the token needs at least 16 characters")

    def signed_in(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "wrong or missing token")

    app = FastAPI(title="docstruct")
    page = files("docstruct").joinpath("page.html").read_text("utf-8")
    safe = [Depends(signed_in)]

    @app.exception_handler(KeyError)
    def missing(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": "there is no such document"}, 404)

    @app.exception_handler(NotReady)
    def not_ready(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(StillWrong)
    def still_wrong(_: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, StillWrong)
        problems = [asdict(problem) for problem in error.problems]
        return JSONResponse({"detail": "add a note to accept it anyway", "problems": problems}, 422)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        rules = "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"
        return HTMLResponse(page, headers={"Content-Security-Policy": rules})

    @app.post("/documents", dependencies=safe, status_code=202)
    def upload(file: UploadFile, tasks: BackgroundTasks) -> dict[str, Any]:
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "the file is bigger than 10 MB")
        id, new = store.add(file.filename or "file", data)
        if new:
            tasks.add_task(process, store, model, id)
        return {"id": id, "new": new}

    @app.get("/documents", dependencies=safe)
    def documents(state: str | None = None) -> list[dict[str, Any]]:
        return store.overview(state)

    @app.get("/documents/{id}", dependencies=safe)
    def document(id: int) -> dict[str, Any]:
        return {**asdict(store.get(id)), "changes": store.changes(id)}

    @app.post("/documents/{id}/accept", dependencies=safe)
    def accept(id: int, review: Review) -> dict[str, str]:
        store.review(id, review.actor, review.invoice, review.note)
        return {"state": "accepted"}

    @app.post("/documents/{id}/reject", dependencies=safe)
    def reject(id: int, rejection: Rejection) -> dict[str, str]:
        store.reject(id, rejection.actor, rejection.note)
        return {"state": "rejected"}

    @app.get("/export.csv", dependencies=safe)
    def export() -> Response:
        out = io.StringIO()
        writer = csv.writer(out)
        names = ["supplier", "number", "date", "due_date", "currency", "subtotal", "tax", "total"]
        writer.writerow(["id", *names])
        for row in store.overview("accepted", 100_000):
            invoice = store.get(row["id"]).invoice
            writer.writerow([row["id"], *(_cell(invoice.get(name)) for name in names)])
        return Response(out.getvalue(), media_type="text/csv")

    return app
