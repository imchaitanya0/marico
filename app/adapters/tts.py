"""Text-to-speech adapter interface plus a fake for tests."""
from __future__ import annotations

from typing import Protocol


class TTSClient(Protocol):
    def speak(self, text: str, language: str) -> bytes: ...


class FakeTTS:
    def __init__(self):
        self.spoken: list[tuple[str, str]] = []

    def speak(self, text: str, language: str) -> bytes:
        self.spoken.append((text, language))
        return b"FAKE-AUDIO:" + text.encode("utf-8")
