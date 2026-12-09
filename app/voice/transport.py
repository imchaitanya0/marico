"""CallTransport (architecture.md 13.1): how audio/text reaches a CallService.
BrowserTransport is the simulated prototype path. TelephonyTransport is the production seam, deliberately
unbuilt: real outbound calls need consent-based numbers, recording consent and DNC checks first."""
from __future__ import annotations

from typing import Protocol

from app.voice.service import CallService


class CallTransport(Protocol):
    def dial(self, retailer_id: str) -> dict: ...
    def send_audio(self, call_id: str, audio: bytes, content_type: str) -> dict: ...
    def send_text(self, call_id: str, text: str, confidence: float = 1.0) -> dict: ...
    def hangup(self, call_id: str) -> dict: ...


class BrowserTransport:
    """Simulated call: the browser mic/speaker (or typed text) talks to the service over HTTP."""

    def __init__(self, service: CallService):
        self._svc = service

    def dial(self, retailer_id: str) -> dict:
        return self._svc.start_call(retailer_id)

    def send_audio(self, call_id: str, audio: bytes, content_type: str = "audio/wav") -> dict:
        return self._svc.audio_turn(call_id, audio, content_type)

    def send_text(self, call_id: str, text: str, confidence: float = 1.0) -> dict:
        return self._svc.text_turn(call_id, text, confidence)

    def hangup(self, call_id: str) -> dict:
        return self._svc.end_call(call_id)


class TelephonyTransport:
    def dial(self, retailer_id: str) -> dict:
        raise NotImplementedError("real telephony is a production-roadmap item (SIP trunk, consent, recording)")

    send_audio = send_text = hangup = dial  # type: ignore[assignment]
