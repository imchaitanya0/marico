"""CallService: one object that runs calls end to end (STT -> Agent -> TTS) and exposes UI-ready state.
Transport-agnostic: BrowserTransport and (future) TelephonyTransport both sit on top of it."""
from __future__ import annotations

import base64
import time
import uuid
from datetime import datetime
from typing import Callable

from app.adapters.llm import LLMClient
from app.agent.engine import Agent
from app.agent.session import CallSession, CallState
from app.core.data import Dataset
from app.core.eligibility import SuppressionList
from app.core.inventory import InventoryProvider
from app.core.oms import Outbox
from app.core.tasks import TaskStore


class UnknownCall(KeyError):
    pass


class _Call:
    def __init__(self, session: CallSession, agent: Agent):
        self.session, self.agent = session, agent
        self.transcript: list[dict] = []


class CallService:
    def __init__(self, ds: Dataset, inventory: InventoryProvider, outbox: Outbox, tasks: TaskStore,
                 suppression: SuppressionList, llm: LLMClient, stt, tts,
                 clock: Callable[[], datetime] = datetime.now,
                 event_sink: Callable[[dict], None] | None = None, call_store=None):
        self.ds, self.inventory, self.outbox, self.tasks, self.suppression = ds, inventory, outbox, tasks, suppression
        self.llm, self.stt, self.tts, self._clock = llm, stt, tts, clock
        self._event_sink, self._calls_db = event_sink, call_store
        self._calls: dict[str, _Call] = {}

    # ---- info ---------------------------------------------------------------
    def health(self) -> dict:
        return {"ok": True, "stt": self.stt is not None, "tts": self.tts is not None, "llm": type(self.llm).__name__}

    def retailers(self) -> list[dict]:
        return [{"id": r.retailer_id, "name": r.name, "city": r.city, "language": r.language,
                 "dnc": self.ds.is_dnc(r.retailer_id)} for r in self.ds.retailers.values()]

    def _get(self, call_id: str) -> _Call:
        try:
            return self._calls[call_id]
        except KeyError:
            raise UnknownCall(call_id) from None

    # ---- speech -------------------------------------------------------------
    def _speak(self, call: _Call, text: str) -> tuple[str | None, bool]:
        """Returns (base64 audio or None, tts_error). On failure the UI speaks the text itself."""
        if not text or self.tts is None:
            return None, bool(text) and self.tts is None
        t0 = time.monotonic()
        try:
            audio = self.tts.speak(text, call.session.language)
        except Exception as exc:
            call.session.emit("tts_error", error=type(exc).__name__, provider=type(self.tts).__name__,
                              latency_ms=round((time.monotonic() - t0) * 1000, 2))
            return None, True
        call.session.emit("tts_call", provider=type(self.tts).__name__, outcome="ok",
                          latency_ms=round((time.monotonic() - t0) * 1000, 2))
        return base64.b64encode(audio).decode(), False

    def _result(self, call: _Call, reply: str, ended: bool, **extra) -> dict:
        audio, tts_error = self._speak(call, reply)
        if reply:
            call.transcript.append({"role": "agent", "text": reply})
            if self._calls_db:
                self._calls_db.add_turn(call.session.call_id, "agent", reply)
        s = call.session
        return {"call_id": s.call_id, "reply": reply, "audio_b64": audio, "tts_error": tts_error,
                "ended": ended, "language": s.language, **extra}

    # ---- lifecycle ----------------------------------------------------------
    def start_call(self, retailer_id: str) -> dict:
        if retailer_id not in self.ds.retailers:
            raise UnknownCall(retailer_id)
        call_id = f"call-{uuid.uuid4().hex[:8]}"
        session = CallSession(self.ds, self.inventory, self.outbox, self.tasks, self.suppression,
                              retailer_id, call_id, self._clock(), self._event_sink)
        call = _Call(session, Agent(session, self.llm))
        self._calls[call_id] = call
        if self._calls_db:
            self._calls_db.start_call(call_id, retailer_id, session.now, session.language)
            if session.call_state is CallState.ENDED:  # blocked before it began (DNC)
                self._calls_db.end_call(call_id, session.now, session.end_reason)
        if session.call_state is CallState.ENDED:
            return self._result(call, "", True)
        return self._result(call, call.agent.open(), False)

    def text_turn(self, call_id: str, text: str, confidence: float = 1.0) -> dict:
        call = self._get(call_id)
        call.transcript.append({"role": "retailer", "text": text, "confidence": confidence})
        if self._calls_db:
            self._calls_db.add_turn(call_id, "retailer", text, confidence)
        r = call.agent.turn(text, confidence)
        return self._result(call, r.text, r.ended, user_text=text, confidence=confidence)

    def audio_turn(self, call_id: str, audio: bytes, content_type: str = "audio/wav") -> dict:
        call = self._get(call_id)
        if self.stt is None:
            raise RuntimeError("STT is not configured; use the text endpoint")
        t0 = time.monotonic()
        try:
            text, conf = self.stt.transcribe(audio, call.session.language, content_type=content_type)
            call.session.emit("stt_call", provider=type(self.stt).__name__, outcome="ok",
                              latency_ms=round((time.monotonic() - t0) * 1000, 2))
        except Exception as exc:
            call.session.emit("stt_error", error=type(exc).__name__, provider=type(self.stt).__name__,
                              latency_ms=round((time.monotonic() - t0) * 1000, 2))
            text, conf = "", 0.0
        return self.text_turn(call_id, text, conf)

    def end_call(self, call_id: str) -> dict:
        call = self._get(call_id)
        call.session.end("CALLER_HANGUP")
        return {"call_id": call_id, "ended": True, "end_reason": call.session.end_reason}

    # ---- UI state -----------------------------------------------------------
    def state(self, call_id: str) -> dict:
        call = self._get(call_id)
        s = call.session
        r = s.retailer
        return {
            "call_id": call_id,
            "retailer": {"id": r.retailer_id, "name": r.name, "city": r.city, "language": r.language,
                         "distributor_id": r.distributor_id},
            "language": s.language,
            "language_tier": s.language_decision.tier.value,
            "call_state": s.call_state.value,
            "conv_state": s.conv_state.value,
            "end_reason": s.end_reason,
            "transcript": list(call.transcript),
            "order": s.builder.order.to_dict() if s.builder else None,
            "submitted_orders": [o.to_dict() for o in self.outbox.all() if o.call_id == call_id],
            "tasks": [{"id": t.task_id, "type": t.type.value, "priority": t.priority, "reason": t.reason,
                       "status": t.status.value} for t in self.tasks.all() if t.call_id == call_id],
            "events": list(s.events),
        }
