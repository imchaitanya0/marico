"""Phase 4: CallService (STT -> agent -> TTS), transports, and the FastAPI surface."""
import base64
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.adapters.llm import ScriptedLLM
from app.adapters.stt import FakeSTT
from app.adapters.tts import FakeTTS
from app.api import create_app
from app.core.eligibility import SuppressionList
from app.core.oms import MockOMS, Outbox
from app.core.tasks import TaskStore
from app.voice.service import CallService, UnknownCall
from app.voice.transport import BrowserTransport, TelephonyTransport
from tests.helpers import FakeInventory

NOW = datetime(2026, 12, 9, 15, 30)


def say(t):
    return json.dumps({"say": t})


def tool(n, **a):
    return json.dumps({"tool": n, "args": a})


class BoomTTS:
    def speak(self, text, language):
        raise RuntimeError("tts down")


def make_service(ds, replies=(), stt=None, tts="fake"):
    sup = SuppressionList()
    return CallService(ds, FakeInventory(ds), Outbox(MockOMS()), TaskStore(ds, sup), sup,
                       ScriptedLLM(list(replies)), stt, FakeTTS() if tts == "fake" else tts, clock=lambda: NOW)


def test_start_call_greets_with_audio_and_state(ds):
    svc = make_service(ds)
    r = svc.start_call("R003")
    assert "Friends Provisions" in r["reply"] and not r["ended"]
    assert base64.b64decode(r["audio_b64"]).startswith(b"FAKE-AUDIO:")
    st = svc.state(r["call_id"])
    assert st["retailer"]["id"] == "R003" and st["call_state"] == "VERIFYING"
    assert st["transcript"][0]["role"] == "agent"


def test_dnc_retailer_is_blocked_and_never_spoken_to(ds):
    svc = make_service(ds)
    r = svc.start_call("R001")
    assert r["ended"] and r["reply"] == "" and r["audio_b64"] is None
    assert svc.state(r["call_id"])["end_reason"] == "BLOCKED_DNC"


def test_text_turn_runs_agent_and_records_transcript(ds):
    svc = make_service(ds, [tool("verify_identity", result="confirmed"), say("Dhanyavaad. Aaj kya chahiye?")])
    cid = svc.start_call("R003")["call_id"]
    r = svc.text_turn(cid, "haan main hi hoon")
    assert r["reply"].startswith("Dhanyavaad") and r["user_text"] == "haan main hi hoon"
    roles = [t["role"] for t in svc.state(cid)["transcript"]]
    assert roles == ["agent", "retailer", "agent"]


def test_audio_turn_uses_stt_and_low_confidence_reasks(ds):
    svc = make_service(ds, [], stt=FakeSTT([("mumble", 0.2)]))
    cid = svc.start_call("R003")["call_id"]
    r = svc.audio_turn(cid, b"RAW", "audio/webm")
    assert r["confidence"] == 0.2 and not r["ended"] and r["reply"]  # re-ask, LLM never consulted


def test_audio_turn_without_stt_is_an_error_not_a_crash(ds):
    svc = make_service(ds, [], stt=None)
    cid = svc.start_call("R003")["call_id"]
    with pytest.raises(RuntimeError):
        svc.audio_turn(cid, b"RAW", "audio/webm")


def test_tts_failure_still_returns_text_so_ui_can_speak_it(ds):
    svc = make_service(ds, tts=BoomTTS())
    r = svc.start_call("R003")
    assert r["reply"] and r["audio_b64"] is None and r["tts_error"] is True


def test_unknown_call_and_retailer(ds):
    svc = make_service(ds)
    with pytest.raises(UnknownCall):
        svc.text_turn("nope", "hi")
    with pytest.raises(UnknownCall):
        svc.start_call("R999")


def test_end_call_cancels_draft_and_is_idempotent(ds):
    svc = make_service(ds, [tool("verify_identity", result="confirmed"), say("ok")])
    cid = svc.start_call("R003")["call_id"]
    svc.text_turn(cid, "yes")
    assert svc.end_call(cid)["ended"] and svc.end_call(cid)["ended"]
    assert svc.state(cid)["call_state"] == "ENDED"


def test_state_exposes_order_tasks_and_events(ds):
    svc = make_service(ds)
    cid = svc.start_call("R003")["call_id"]
    st = svc.state(cid)
    assert st["order"]["retailer_id"] == "R003" and st["order"]["lines"] == []
    assert isinstance(st["tasks"], list) and any(e["event_type"] == "agent_opening" for e in st["events"])


def test_browser_transport_delegates_and_telephony_is_not_built(ds):
    svc = make_service(ds, [say("hello")])
    bt = BrowserTransport(svc)
    cid = bt.dial("R003")["call_id"]
    assert bt.send_text(cid, "hi")["reply"] == "hello"
    assert bt.hangup(cid)["ended"]
    with pytest.raises(NotImplementedError):
        TelephonyTransport().dial("R003")


# ---- HTTP surface -------------------------------------------------------------------
@pytest.fixture
def client(ds):
    svc = make_service(ds, [say("Dhanyavaad")], stt=FakeSTT([("haan", 0.9)]))
    return TestClient(create_app(svc))


def test_api_flow(client):
    assert client.get("/api/health").json()["stt"] is True
    rs = client.get("/api/retailers").json()
    assert any(r["id"] == "R003" for r in rs)
    call = client.post("/api/calls", json={"retailer_id": "R003"}).json()
    cid = call["call_id"]
    t = client.post(f"/api/calls/{cid}/text", json={"text": "haan"}).json()
    assert t["reply"] == "Dhanyavaad"
    assert client.get(f"/api/calls/{cid}").json()["call_id"] == cid
    assert client.post(f"/api/calls/{cid}/end").json()["ended"] is True


def test_api_audio_endpoint_takes_raw_body(client):
    cid = client.post("/api/calls", json={"retailer_id": "R003"}).json()["call_id"]
    r = client.post(f"/api/calls/{cid}/audio", content=b"RAW", headers={"content-type": "audio/webm"})
    assert r.status_code == 200 and r.json()["user_text"] == "haan"


def test_api_errors_are_clean(client):
    assert client.post("/api/calls", json={"retailer_id": "R999"}).status_code == 404
    assert client.get("/api/calls/zzz").status_code == 404
    assert client.post("/api/calls/zzz/text", json={"text": "x"}).status_code == 404


def test_ui_page_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"] and "Marico" in r.text
