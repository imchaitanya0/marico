"""Phase 3: language policy, guards, session and the tool layer (identity gate, order, tasks)."""
import json
from datetime import datetime

import pytest

from app.agent.guards import check_reply, is_explicit_yes, numbers_in
from app.agent.language import Tier, decide
from app.agent.session import CallSession, CallState
from app.agent.tools import ToolLayer
from app.config import Settings
from app.core.eligibility import SuppressionList
from app.core.oms import MockOMS, Outbox
from app.core.order import OrderStatus
from app.core.tasks import TaskStore, TaskType
from tests.helpers import FakeInventory

NOW = datetime(2026, 12, 9, 15, 30)
RID = "R003"  # Friends Provisions, Hindi, D001


def make_session(ds, rid=RID, call_id="call-1"):
    sup = SuppressionList()
    return CallSession(ds, FakeInventory(ds), Outbox(MockOMS()), TaskStore(ds, sup), sup, rid, call_id, NOW)


@pytest.fixture
def sess(ds):
    return make_session(ds)


@pytest.fixture
def tools(sess):
    return ToolLayer(sess)


@pytest.fixture
def verified(tools):
    assert tools.execute("verify_identity", {"result": "confirmed"})["ok"]
    return tools


# ---- config -----------------------------------------------------------------
def test_settings_reads_gemini_key_and_hides_it(tmp_path):
    f = tmp_path / ".env"
    f.write_text("GEMINI_API_KEY=g_SECRET\n")
    s = Settings.from_env_file(f)
    assert s.gemini_api_key == "g_SECRET" and "g_SECRET" not in repr(s)


# ---- language capability (13.6) ----------------------------------------------
def test_language_tiers():
    assert decide("Hindi").tier is Tier.FULL and not decide("Hindi").ask_consent
    d = decide("Tamil")
    assert d.tier is Tier.DEGRADED and d.effective == "Tamil" and d.confirm_key_numbers
    a = decide("Assamese")
    assert a.tier is Tier.NONE and a.effective == "Hindi" and a.ask_consent and a.offer_callback
    assert decide("Klingon").tier is Tier.NONE


# ---- guards -------------------------------------------------------------------
@pytest.mark.parametrize("t", ["haan", "Yes, confirm", "ji haan theek hai", "हाँ", "sahi hai", "confirm kar do"])
def test_explicit_yes(t):
    assert is_explicit_yes(t)


@pytest.mark.parametrize("t", ["hmm", "", "haan lekin 5 nahi 10", "pata nahi", "no", "nahi", "ek minute", "yes but make it 20", "acha"])
def test_not_explicit_yes(t):
    assert not is_explicit_yes(t)


def test_numbers_in_handles_commas_and_currency():
    assert numbers_in("total ₹2,640 for 15") == {2640.0, 15.0}


def test_reply_guard_blocks_ungrounded_price_discount_and_reservation():
    assert check_reply("Yeh ₹999 ka hai", {176.0})
    assert not check_reply("Yeh ₹176 ka hai", {176.0})
    assert check_reply("Main 10% discount de dunga", set())
    assert check_reply("Stock reserved hai aapke liye", set())
    assert not check_reply("Theek hai, main aapka order note kar leta hoon", set())


# ---- session / identity gate ----------------------------------------------------
def test_dnc_retailer_never_connects(ds):
    s = make_session(ds, "R001")
    assert s.call_state is CallState.ENDED and s.end_reason == "BLOCKED_DNC"
    assert ToolLayer(s).execute("get_retailer_context", {})["error"] == "CALL_ENDED"


def test_tools_blocked_before_verification(tools):
    for name, args in [("get_retailer_context", {}), ("check_stock", {"sku": "P001"}),
                       ("propose_line", {"sku": "P001", "qty": 5}), ("get_order_summary", {})]:
        assert tools.execute(name, args)["error"] == "IDENTITY_NOT_VERIFIED"


def test_wrong_person_closes_without_disclosure(tools, sess):
    r = tools.execute("verify_identity", {"result": "denied"})
    assert r["ok"] and sess.gate.status.value == "FAILED"
    assert tools.execute("get_retailer_context", {})["error"] == "IDENTITY_NOT_VERIFIED"
    assert sess.call_state is CallState.WRAP_UP


def test_two_unclear_answers_fail_safe(tools, sess):
    tools.execute("verify_identity", {"result": "unclear"})
    tools.execute("verify_identity", {"result": "unclear"})
    assert sess.gate.status.value == "FAILED"


# ---- context, catalogue, stock -----------------------------------------------------
def test_context_after_verification_has_suggestions_and_snapshot_info(verified):
    r = verified.execute("get_retailer_context", {})
    assert r["ok"] and r["shop_name"] == "Friends Provisions" and r["suggestions"]
    assert r["stock_source"] == "snapshot" and r["stock_stale"] is True


def test_catalogue_ambiguity_forces_clarify(verified):
    r = verified.execute("search_catalogue", {"query": "saffola gold"})
    assert r["needs_clarification"] and len(r["candidates"]) > 1
    one = verified.execute("search_catalogue", {"query": "parachute 500 ml"})
    assert not one["needs_clarification"] and one["candidates"][0]["sku"] == "P001"
    assert verified.execute("search_catalogue", {"query": "zzz"})["error"] == "UNKNOWN_PRODUCT"


def test_check_stock_reports_source_asof_no_reservation(verified):
    r = verified.execute("check_stock", {"sku": "P012"})
    assert r["units"] == 0 and r["source"] == "snapshot" and r["reserved"] is False and r["as_of"] == "2026-11-20"


# ---- order tools -----------------------------------------------------------------------
def test_order_rules_surface_as_error_codes(verified):
    assert verified.execute("propose_line", {"sku": "P012", "qty": 1})["error"] == "EXCEEDS_STOCK"
    assert verified.execute("propose_line", {"sku": "P001", "qty": 2, "unit": "box"})["error"] == "UNIT_CLARIFICATION_REQUIRED"
    assert verified.execute("propose_line", {"sku": "P001", "qty": "a few"})["error"] == "INVALID_QUANTITY"
    assert verified.execute("propose_line", {"sku": "P001"})["error"] == "BAD_ARGUMENTS"
    assert verified.execute("nope", {})["error"] == "UNKNOWN_TOOL"


def test_confirm_requires_readback_at_current_version_and_real_yes(verified, sess):
    verified.execute("propose_line", {"sku": "P001", "qty": 15})
    sess.last_user_text = "haan"
    assert verified.execute("confirm_order", {"version": 1, "explicit_yes": True})["error"] == "READBACK_REQUIRED"
    s = verified.execute("get_order_summary", {})
    assert s["total"] == 2640 and s["version"] == 1
    sess.last_user_text = "hmm"
    assert verified.execute("confirm_order", {"version": 1, "explicit_yes": True})["error"] == "NOT_EXPLICIT"
    assert sess.builder.status is OrderStatus.DRAFT
    sess.last_user_text = "haan"
    r = verified.execute("confirm_order", {"version": 1, "explicit_yes": True})
    assert r["ok"] and r["status"] == "ACCEPTED_BY_OMS" and r["subject_to_distributor_confirmation"] is True


def test_correction_after_readback_needs_new_readback(verified, sess):
    verified.execute("propose_line", {"sku": "P001", "qty": 10})
    verified.execute("get_order_summary", {})
    verified.execute("update_line", {"sku": "P001", "qty": 15})
    sess.last_user_text = "haan"
    assert verified.execute("confirm_order", {"version": 2, "explicit_yes": True})["error"] == "READBACK_REQUIRED"
    verified.execute("get_order_summary", {})
    assert verified.execute("confirm_order", {"version": 2, "explicit_yes": True})["ok"]
    assert sess.builder.order.lines["P001"].qty == 15


def test_cross_sell_offered_once_and_only_with_order(verified):
    assert verified.execute("suggest_cross_sell", {})["error"] == "NO_ORDER_YET"
    verified.execute("propose_line", {"sku": "P001", "qty": 5})
    first = verified.execute("suggest_cross_sell", {})
    assert first["ok"] and first["suggestion"]["sku"] in {"P012", "P013", "P014", "P015"}
    assert first["suggestion"]["sku"] != "P012"  # out of stock
    again = verified.execute("suggest_cross_sell", {})
    assert again["suggestion"] is None


# ---- task tools: never touch the order ----------------------------------------------------
def test_callback_complaint_escalation_insight_create_tasks_no_order(verified, sess):
    assert verified.execute("create_callback", {"note": "busy, after 5 PM"})["task_id"]
    assert verified.execute("log_complaint", {"details": "wrong quantity last time"})["task_id"]
    e = verified.execute("escalate_to_human", {"reason": "wants sales rep", "summary": "asked for rep"})
    assert e["ok"] and e["task_id"] and e["due_at"]
    assert verified.execute("log_market_insight", {"details": "competitor scheme"})["task_id"]
    assert sess.builder.order.lines == {} and sess.builder.status is OrderStatus.DRAFT
    types = {t.type for t in sess.tasks._tasks.values()}
    assert types == {TaskType.CALLBACK, TaskType.COMPLAINT, TaskType.ESCALATION, TaskType.INSIGHT}


def test_dnc_available_unverified_cancels_draft_and_suppresses(tools, sess):
    r = tools.execute("mark_do_not_call", {})
    assert r["ok"] and sess.suppression.is_dnc(RID)
    assert sess.call_state is CallState.WRAP_UP


def test_dnc_cancels_open_draft(verified, sess):
    verified.execute("propose_line", {"sku": "P001", "qty": 5})
    verified.execute("mark_do_not_call", {})
    assert sess.builder.status is OrderStatus.CANCELLED


def test_call_drop_cancels_draft_never_commits(verified, sess):
    verified.execute("propose_line", {"sku": "P001", "qty": 5})
    sess.end("DROPPED")
    assert sess.builder.status is OrderStatus.CANCELLED and sess.end_reason == "DROPPED"


def test_switch_language_applies_policy_and_logs(verified, sess):
    r = verified.execute("switch_language", {"language": "Assamese"})
    assert r["effective"] == "Hindi" and r["ask_consent"] is True
    assert any(e["event_type"] == "language_fallback" for e in sess.events)


def test_events_are_structured(verified, sess):
    verified.execute("check_stock", {"sku": "P001"})
    e = sess.events[-1]
    assert {"call_id", "retailer_id", "event_type", "ts"} <= set(e) and json.dumps(e)
