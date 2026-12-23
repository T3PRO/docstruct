import json
from typing import Any

import anthropic
import httpx
import httpx2
import pytest

from docstruct.models import Claude, ModelError, Ollama, make_model

SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}


def test_ollama() -> None:
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": '{"a": 1}'}, "done_reason": "stop"})

    assert Ollama(transport=httpx.MockTransport(handle)).fill("s", "u", SCHEMA) == '{"a": 1}'
    assert (seen[0]["format"], seen[0]["think"]) == (SCHEMA, False)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(200, json={}), "failed"),
        (httpx.Response(500), "failed"),
        (
            httpx.Response(200, json={"message": {"content": "{"}, "done_reason": "length"}),
            "cut off",
        ),
    ],
)
def test_bad_ollama_replies(reply: httpx.Response, message: str) -> None:
    with pytest.raises(ModelError, match=message):
        Ollama(transport=httpx.MockTransport(lambda _: reply)).fill("s", "u", SCHEMA)


def claude(status: int, body: dict[str, Any], seen: list[dict[str, Any]]) -> Claude:
    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(status, json=body)

    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle))
    return Claude(client=anthropic.Anthropic(api_key="test", http_client=http, max_retries=0))


def message(stop_reason: str) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [{"type": "text", "text": '{"a": 1}'}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def test_claude() -> None:
    seen: list[dict[str, Any]] = []
    assert claude(200, message("end_turn"), seen).fill("s", "u", SCHEMA) == '{"a": 1}'
    assert seen[0]["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    with pytest.raises(ModelError, match="refusal"):
        claude(200, message("refusal"), seen).fill("s", "u", SCHEMA)
    error = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}
    with pytest.raises(ModelError, match="429"):
        claude(429, error, seen).fill("s", "u", SCHEMA)


def test_make_model() -> None:
    assert make_model("ollama", "x").name == "ollama/x"
    with pytest.raises(ValueError, match="unknown"):
        make_model("other")
