"""Language models that fill in a JSON schema."""

from __future__ import annotations

import os
from typing import Any, Protocol

import httpx


class ModelError(RuntimeError):
    """The model gave no usable reply."""


class Model(Protocol):
    name: str

    def fill(self, system: str, text: str, schema: dict[str, Any]) -> str:
        """JSON text that should match `schema`. The caller has to validate it."""
        ...


class Ollama:
    def __init__(
        self,
        model: str = "qwen3.5:4b",
        context: int = 8192,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = f"ollama/{model}"
        self.model = model
        self.context = context
        url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        self._http = httpx.Client(base_url=url, timeout=600, transport=transport)

    def fill(self, system: str, text: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self.model,
            "stream": False,
            "think": False,
            "format": schema,
            "options": {"temperature": 0, "num_predict": 1500, "num_ctx": self.context},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
        }
        try:
            response = self._http.post("/api/chat", json=body)
            response.raise_for_status()
            reply = response.json()
            content = str(reply["message"]["content"])
        except httpx.ConnectError as error:
            raise ModelError("Ollama is not running") from error
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise ModelError(f"Ollama request failed: {error}") from error
        if reply.get("done_reason") == "length":
            raise ModelError("the reply was cut off")
        return content


class Claude:
    def __init__(self, model: str = "claude-opus-5-6", client: Any = None) -> None:
        import anthropic

        self.name = f"claude/{model}"
        self.model = model
        self._client: anthropic.Anthropic = client or anthropic.Anthropic()

    def fill(self, system: str, text: str, schema: dict[str, Any]) -> str:
        import anthropic

        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": text}],
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": schema},
                },
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.APIStatusError as error:
            raise ModelError(f"Claude returned {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise ModelError("could not reach the Claude API") from error
        if response.stop_reason != "end_turn":
            raise ModelError(f"Claude gave no usable output: {response.stop_reason}")
        return "".join(block.text for block in response.content if block.type == "text")


def make_model(kind: str, model: str | None = None) -> Model:
    if kind == "ollama":
        return Ollama(model) if model else Ollama()
    if kind == "claude":
        return Claude(model) if model else Claude()
    raise ValueError(f"unknown provider {kind!r}")
