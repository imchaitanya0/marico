"""LLM adapter interface plus a scripted mock for tests and offline demo."""
from __future__ import annotations

from typing import Protocol


class LLMError(Exception):
    """Raised when the LLM provider fails or a scripted mock runs out of replies."""


class LLMClient(Protocol):
    def complete(self, messages: list[dict]) -> str: ...


class ScriptedLLM:
    """Replays canned replies in order; records every call for assertions."""

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls: list[list[dict]] = []

    def complete(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        if not self._replies:
            raise LLMError("scripted LLM exhausted")
        return self._replies.pop(0)
