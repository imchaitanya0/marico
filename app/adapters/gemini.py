"""Google Gemini adapter (free tier) behind the LLMClient interface. Stdlib only.

Free-tier hygiene: a client-side requests-per-minute cap (so we sleep instead of burning 429s) and a
model fallback list (a retired model, 404, or an exhausted quota, 429, moves to the next model, which
has its own quota). The API key is sent in a header, never in the URL, and never appears in errors or repr."""
from __future__ import annotations

import time
from collections import deque
from typing import Callable

from app.adapters.http import HttpStatusError, post_json
from app.adapters.llm import LLMError

Transport = Callable[[str, dict, dict, float], dict]

# Verified live on 2026-12-10 with the project key. gemini-2.5-* are retired for new keys.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ("gemini-3.1-flash-lite",)
_SKIP_CODES = {404, 429, 503}


class GeminiLLM:
    def __init__(self, api_key: str | None, model: str = DEFAULT_MODEL, timeout: float = 20.0,
                 temperature: float = 0.2, transport: Transport | None = None,
                 fallback_models: tuple[str, ...] = FALLBACK_MODELS, max_rpm: int = 10,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not configured")
        self._key = api_key
        self.model, self.timeout, self.temperature = model, timeout, temperature
        self._models = [model, *[m for m in fallback_models if m != model]]
        self._dead: set[str] = set()
        self._transport = transport or post_json
        self._max_rpm, self._clock, self._sleep = max_rpm, clock, sleep
        self._stamps: dict[str, deque] = {}

    def __repr__(self) -> str:
        return f"GeminiLLM(model={self.model!r})"

    def _throttle(self, model: str) -> None:
        q = self._stamps.setdefault(model, deque())
        now = self._clock()
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) >= self._max_rpm:
            self._sleep(max(0.0, 60 - (now - q[0])))
            now = self._clock()
            while q and now - q[0] >= 60:
                q.popleft()
        q.append(now)

    def complete(self, messages: list[dict]) -> str:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        if not contents or contents[0]["role"] == "model":
            contents.insert(0, {"role": "user", "parts": [{"text": "[call connected]"}]})
        body: dict = {"contents": contents,
                      "generationConfig": {"responseMimeType": "application/json", "temperature": self.temperature}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        headers = {"x-goog-api-key": self._key}
        last_code = None
        for model in [m for m in self._models if m not in self._dead] or self._models:
            self._throttle(model)
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                data = self._transport(url, headers, body, self.timeout)
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError("gemini returned no usable candidate") from exc
            except HttpStatusError as exc:
                last_code = exc.code
                if exc.code == 404:
                    self._dead.add(model)
                if exc.code in _SKIP_CODES:
                    continue
                raise LLMError(f"gemini request failed: HTTP {exc.code}") from None
            except Exception as exc:  # network: report the type only, messages may echo the key
                raise LLMError(f"gemini request failed: {type(exc).__name__}") from None
        if last_code == 429:
            raise LLMError("gemini rate limited (free-tier quota); try again shortly")
        raise LLMError(f"gemini unavailable: HTTP {last_code}")
