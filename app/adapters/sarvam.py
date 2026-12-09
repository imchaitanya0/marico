"""Sarvam STT (saaras) and TTS (bulbul) adapters. Stdlib only; transports are injectable for tests.
Facts below were read from docs.sarvam.ai on 2026-12-10 and are re-verified live by scripts/live_check.py."""
from __future__ import annotations

import base64
from typing import Callable

from app.adapters.http import HttpStatusError, post_json, post_multipart

STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"
TTS_MAX_CHARS = 2500

STT_CODES = {"Hindi": "hi-IN", "English": "en-IN", "Tamil": "ta-IN", "Telugu": "te-IN", "Gujarati": "gu-IN",
             "Marathi": "mr-IN", "Kannada": "kn-IN", "Malayalam": "ml-IN", "Bengali": "bn-IN",
             "Odia": "od-IN", "Assamese": "as-IN"}
TTS_CODES = {k: v for k, v in STT_CODES.items() if k != "Assamese"}  # Sarvam TTS has no Assamese

_EXT = {"webm": "webm", "ogg": "ogg", "wav": "wav", "x-wav": "wav", "mpeg": "mp3", "mp3": "mp3", "mp4": "mp4", "aac": "aac"}


class SpeechError(Exception):
    """STT/TTS provider failure or unsupported request. Never contains the API key."""


def _ext(content_type: str) -> str:
    sub = content_type.split(";")[0].split("/")[-1].strip().lower()
    return _EXT.get(sub, "wav")


class SarvamSTT:
    def __init__(self, api_key: str | None, model: str = "saaras:v4", timeout: float = 25.0,
                 transport: Callable | None = None):
        if not api_key:
            raise SpeechError("SARVAM_API_KEY is not configured")
        self._key, self.model, self.timeout = api_key, model, timeout
        self._transport = transport or post_multipart

    def __repr__(self) -> str:
        return f"SarvamSTT(model={self.model!r})"

    def transcribe(self, audio: bytes, language: str, content_type: str = "audio/wav") -> tuple[str, float]:
        """Sarvam returns no per-utterance confidence, so a non-empty transcript scores 1.0 and an empty
        one (or any provider error) scores 0.0, which makes the agent re-ask."""
        fields = {"model": self.model, "language_code": STT_CODES.get(language, "unknown"), "mode": "transcribe"}
        file = ("file", f"audio.{_ext(content_type)}", audio, content_type.split(";")[0] or "audio/wav")
        try:
            data = self._transport(STT_URL, {"api-subscription-key": self._key}, fields, file, self.timeout)
        except Exception:
            return "", 0.0
        text = str(data.get("transcript") or "").strip()
        return (text, 1.0) if text else ("", 0.0)


class SarvamTTS:
    def __init__(self, api_key: str | None, model: str = "bulbul:v3", speaker: str = "priya",
                 timeout: float = 25.0, transport: Callable | None = None):
        if not api_key:
            raise SpeechError("SARVAM_API_KEY is not configured")
        self._key, self.model, self.speaker, self.timeout = api_key, model, speaker, timeout
        self._transport = transport or post_json

    def __repr__(self) -> str:
        return f"SarvamTTS(model={self.model!r}, speaker={self.speaker!r})"

    def speak(self, text: str, language: str) -> bytes:
        code = TTS_CODES.get(language)
        if code is None:
            raise SpeechError(f"no Sarvam TTS for {language}")
        if len(text) > TTS_MAX_CHARS:
            raise SpeechError("text too long for one TTS request")
        body = {"text": text, "language_code": code, "model": self.model, "speaker": self.speaker}
        try:
            data = self._transport(TTS_URL, {"api-subscription-key": self._key}, body, self.timeout)
        except HttpStatusError as exc:
            raise SpeechError(f"sarvam tts failed: HTTP {exc.code}") from None
        except Exception as exc:
            raise SpeechError(f"sarvam tts failed: {type(exc).__name__}") from None
        audios = data.get("audios") or []
        if not audios:
            raise SpeechError("sarvam tts returned no audio")
        return base64.b64decode(audios[0])
