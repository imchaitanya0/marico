"""Phase 3: agent loop with a scripted LLM (scenarios), plus the Gemini adapter."""
import json

import pytest

from app.adapters.gemini import GeminiLLM
from app.adapters.llm import LLMError, ScriptedLLM
from app.agent.engine import Agent
from app.config import Settings
from app.core.order import OrderStatus
from app.core.tasks import TaskType
from tests.unit.test_agent_tools import make_session


def tool(name, **args):
    return json.dumps({"tool": name, "args": args})


def say(text):
    return json.dumps({"say": text})


def agent_for(ds, replies, rid="R003"):
    s = make_session(ds, rid)
    llm = ScriptedLLM(replies)
    return Agent(s, llm), s, llm


# ---- opening ------------------------------------------------------------------
def test_opening_discloses_ai_and_names_shop_only(ds):
    a, s, llm = agent_for(ds, [])
    text = a.open()
    assert "Friends Provisions" in text and "AI" in text
    assert llm.calls == []


# ---- CS01 happy path, with consent -----------------------------------------------
def test_cs01_full_order_flow(ds):
    a, s, llm = agent_for(ds, [
        tool("verify_identity", result="confirmed"), say("Dhanyavaad. Aaj kya chahiye?"),
        tool("propose_line", sku="P001", qty=15), tool("get_order_summary"),
        say("Parachute 500 ml, 15 piece, kul ₹2640. Confirm karein?"),
        tool("confirm_order", version=1, explicit_yes=True),
        say("Aapka order capture ho gaya hai."),
    ])
    a.open()
    assert "Aaj kya" in a.turn("haan main hi hoon").text
    r2 = a.turn("Parachute 500 ml 15 bhej do")
    assert "₹2640" in r2.text
    assert s.builder.status is OrderStatus.DRAFT  # nothing committed before explicit yes
    r3 = a.turn("haan")
    assert "capture" in r3.text and s.builder.status is OrderStatus.CONFIRMED or s.builder.order.status is OrderStatus.ACCEPTED_BY_OMS
    assert s.builder.order.status is OrderStatus.ACCEPTED_BY_OMS


def test_llm_cannot_force_confirm_on_hedge(ds):
    a, s, _ = agent_for(ds, [
        tool("verify_identity", result="confirmed"), say("ok"),
        tool("propose_line", sku="P001", qty=15), tool("get_order_summary"), say("Confirm?"),
        tool("confirm_order", version=1, explicit_yes=True), say("Theek hai, kya aap pakka hain?"),
    ])
    a.open(); a.turn("haan"); a.turn("15 Parachute 500ml")
    r = a.turn("hmm")
    assert s.builder.status is OrderStatus.DRAFT and r.text


# ---- CS15 wrong person: no data in any LLM message ------------------------------------
def test_cs15_wrong_person_no_private_data_sent_to_llm(ds):
    a, s, llm = agent_for(ds, [tool("verify_identity", result="denied"), say("Maaf kijiye, galat number. Dhanyavaad.")])
    a.open()
    r = a.turn("nahi, yeh woh dukaan nahi hai")
    assert r.ended and s.end_reason == "WRONG_PERSON"
    blob = json.dumps(llm.calls)
    for secret in ("P017", "last_order_qty", "typical_order_value", "recommendations"):
        assert secret not in blob


# ---- CS18 low-confidence ASR -----------------------------------------------------------
def test_cs18_low_confidence_reasks_without_llm_then_escalates(ds):
    a, s, llm = agent_for(ds, [])
    a.open()
    for _ in range(2):
        r = a.turn("p... b... pandrah?", asr_confidence=0.3)
        assert not r.ended
    r = a.turn("???", asr_confidence=0.2)
    assert llm.calls == []
    assert any(t.type is TaskType.ESCALATION for t in s.tasks._tasks.values())


def test_good_turn_resets_low_confidence_counter(ds):
    a, s, _ = agent_for(ds, [tool("verify_identity", result="confirmed"), say("ok")])
    a.open()
    a.turn("???", asr_confidence=0.2); a.turn("???", asr_confidence=0.2)
    a.turn("haan", asr_confidence=0.9)
    a.turn("???", asr_confidence=0.2)
    assert not s.tasks._tasks


# ---- guardrails: CS08 no discount, ungrounded price -------------------------------------
def test_cs08_discount_promise_is_blocked_and_rewritten(ds):
    a, s, llm = agent_for(ds, [
        say("Haan, main 10% discount de dunga!"),
        say("Maaf kijiye, main sirf billing price par order le sakta hoon."),
    ])
    a.open()
    r = a.turn("thoda discount do na")
    assert "discount" not in r.text.lower() and "billing price" in r.text
    assert any(e["event_type"] == "guard_blocked" for e in s.events)
    assert "violat" in llm.calls[1][-1]["content"].lower()


def test_persistent_violation_falls_back_to_safe_line(ds):
    a, s, _ = agent_for(ds, [say("₹999 discount"), say("₹999 discount"), say("₹999 discount")])
    a.open()
    r = a.turn("rate?")
    assert "999" not in r.text and r.text


# ---- robustness ---------------------------------------------------------------------------
def test_invalid_json_is_repaired_once(ds):
    a, _, _ = agent_for(ds, ["not json at all", say("Ji, boliye.")])
    a.open()
    assert a.turn("hello").text == "Ji, boliye."


def test_json_in_code_fence_is_accepted(ds):
    a, _, _ = agent_for(ds, ["```json\n" + say("Ji.") + "\n```"])
    a.open()
    assert a.turn("hello").text == "Ji."


def test_provider_failure_gives_safe_reply_and_callback_task_after_repeats(ds):
    a, s, _ = agent_for(ds, [])  # exhausted LLM raises LLMError
    a.open()
    r1 = a.turn("hello")
    assert r1.text and not r1.ended
    a.turn("hello"); a.turn("hello")
    assert any(t.type is TaskType.CALLBACK for t in s.tasks._tasks.values())
    assert any(e["event_type"] == "llm_error" for e in s.events)


def test_tool_step_budget_prevents_loops(ds):
    a, s, _ = agent_for(ds, [tool("get_retailer_context")] * 20)
    a.open()
    r = a.turn("hi")
    assert r.text  # safe fallback, no infinite loop


# ---- CS05 language switch keeps context ------------------------------------------------------
def test_cs05_language_switch_keeps_history(ds):
    a, s, llm = agent_for(ds, [
        tool("verify_identity", result="confirmed"), say("Namaste, boliye."),
        tool("switch_language", language="English"), say("Sure, in English. What do you need?"),
    ])
    a.open(); a.turn("haan"); r = a.turn("Can we speak in English please?")
    assert "English" in r.text
    assert any("haan" in m["content"] for m in llm.calls[-1])  # earlier context retained


# ---- CS02 / CS10 / CS16 / CS06 / CS19 end-to-end via tasks -------------------------------------
def test_cs16_do_not_call_ends_call_and_flags(ds):
    a, s, _ = agent_for(ds, [tool("verify_identity", result="confirmed"), say("ok"),
                             tool("mark_do_not_call"), say("Theek hai, dobara call nahi karenge.")])
    a.open(); a.turn("haan")
    r = a.turn("dobara call mat karna")
    assert r.ended and s.suppression.is_dnc("R003")


def test_cs02_busy_creates_callback_no_order(ds):
    a, s, _ = agent_for(ds, [tool("verify_identity", result="confirmed"), say("ok"),
                             tool("create_callback", note="after 5 PM"), say("Main 5 baje ke baad call karungi.")])
    a.open(); a.turn("haan"); a.turn("abhi busy hoon, 5 baje baad karo")
    assert s.builder.order.lines == {}
    assert any(t.type is TaskType.CALLBACK for t in s.tasks._tasks.values())


# ---- Gemini adapter ---------------------------------------------------------------------------
def test_gemini_request_shape_and_parse():
    seen = {}

    def transport(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=body)
        return {"candidates": [{"content": {"parts": [{"text": '{"say":"hi"}'}]}}]}

    llm = GeminiLLM("KEY123", model="gemini-test", transport=transport)
    out = llm.complete([{"role": "system", "content": "SYS"}, {"role": "user", "content": "u1"},
                        {"role": "assistant", "content": "a1"}, {"role": "user", "content": "u2"}])
    assert out == '{"say":"hi"}'
    assert "gemini-test:generateContent" in seen["url"] and "KEY123" not in seen["url"]
    assert seen["headers"]["x-goog-api-key"] == "KEY123"
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert [c["role"] for c in seen["body"]["contents"]] == ["user", "model", "user"]
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert "KEY123" not in repr(llm)


def test_gemini_errors_become_llmerror_without_key():
    def boom(url, headers, body, timeout):
        raise OSError("connection failed for KEY123")

    with pytest.raises(LLMError) as e:
        GeminiLLM("KEY123", transport=boom).complete([{"role": "user", "content": "x"}])
    assert "KEY123" not in str(e.value)


def test_gemini_empty_candidates_is_error():
    with pytest.raises(LLMError):
        GeminiLLM("K", transport=lambda *a: {"candidates": []}).complete([{"role": "user", "content": "x"}])


def test_gemini_requires_key():
    with pytest.raises(LLMError):
        GeminiLLM("")
