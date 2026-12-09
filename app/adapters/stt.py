"""Speech-to-text adapter interface plus a fake for tests."""
from __future__ import annotations

from typing import Protocol


class STTClient(Protocol):
    def transcribe(self, audio: bytes, language: str, content_type: str = "audio/wav") -> tuple[str, float]:
        """Return (text, confidence in 0..1)."""
        ...


class FakeSTT:
    def __init__(self, results: list[tuple[str, float]]):
        self._results = list(results)

    def transcribe(self, audio: bytes, language: str, content_type: str = "audio/wav") -> tuple[str, float]:
        if not self._results:
            raise RuntimeError("fake STT exhausted")
        return self._results.pop(0)
