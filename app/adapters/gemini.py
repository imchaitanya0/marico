"""Google Gemini adapter (free tier) behind the LLMClient interface. Stdlib only.
The API key is sent in a header, never in the URL, and never appears in errors or repr."""
from __future__ import annotations

import json
import urllib.request
from typing import Callable

from app.adapters.llm import LLMError

Transport = Callable[[str, dict, dict, float], dict]


def _urllib_transport(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https endpoint
        return json.loads(resp.read())


class GeminiLLM:
    def __init__(self, api_key: str | None, model: str = "gemini-2.5-flash", timeout: float = 20.0,
                 temperature: float = 0.2, transport: Transport | None = None):
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not configured")
        self._key = api_key
        self.model, self.timeout, self.temperature = model, timeout, temperature
        self._transport = transport or _urllib_transport

    def __repr__(self) -> str:
        return f"GeminiLLM(model={self.model!r})"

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
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        try:
            data = self._transport(url, {"Content-Type": "application/json", "x-goog-api-key": self._key}, body, self.timeout)
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("gemini returned no usable candidate") from exc
        except Exception as exc:  # network/HTTP: report the type only, messages may echo the key
            raise LLMError(f"gemini request failed: {type(exc).__name__}") from None
