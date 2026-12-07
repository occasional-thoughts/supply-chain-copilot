"""Talking to a language model.

The agent only needs one thing from a model: given the conversation and a JSON
schema, return text that matches the schema. That is the whole interface
(`LLMClient.chat`), so the model can be swapped, and tests can use a scripted
stand-in with no model at all.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx


class LLMError(Exception):
    """The model could not be reached or gave an unusable reply."""


class LLMClient(Protocol):
    def chat(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        """Return the model's reply as text. It must match `schema`."""
        ...


class OllamaClient:
    """A local model served by Ollama.

    `format=schema` makes Ollama constrain the output to the schema while it
    generates, so the model cannot produce malformed JSON or an action outside
    the list we allow. `think=False` turns off the model's long hidden
    reasoning, which is slow and not needed for choosing a tool.
    """

    def __init__(
        self,
        model: str = "qwen3:8b",
        base_url: str = "http://127.0.0.1:11434",
        temperature: float = 0.0,
        seed: int = 42,
        num_ctx: int = 8192,
        timeout: float = 300.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.model = model
        self._url = base_url.rstrip("/") + "/api/chat"
        self._options = {"temperature": temperature, "seed": seed, "num_ctx": num_ctx}
        self._timeout = timeout
        self._client = client or httpx.Client()

    def chat(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "think": False,
            "options": self._options,
        }
        try:
            response = self._client.post(self._url, json=payload, timeout=self._timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"could not reach the model server: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise LLMError(f"model server returned {response.status_code}: {response.text[:200]}")
        try:
            return response.json()["message"]["content"]
        except (KeyError, ValueError) as exc:
            raise LLMError("unexpected reply from the model server") from exc


class ScriptedLLM:
    """A stand-in model for tests: replies with a fixed list of answers, in order.

    Each reply is a dict (turned into JSON) or a raw string (to simulate a bad reply).
    It records what it was sent, so tests can check what the agent showed the model.
    """

    def __init__(self, replies: list[dict[str, Any] | str]) -> None:
        self._replies = list(replies)
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        self.calls.append([dict(m) for m in messages])
        if not self._replies:
            raise LLMError("the scripted model ran out of replies")
        reply = self._replies.pop(0)
        return reply if isinstance(reply, str) else json.dumps(reply)
