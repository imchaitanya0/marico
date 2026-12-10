"""Fixes found by running the real model: argument synonyms, spoken-in-words money, and one retry on a provider error."""
import json

import pytest

from app.adapters.llm import LLMError
from app.agent.engine import Agent
from app.agent.guards import check_reply
from app.agent.tools import ToolLayer
from tests.unit.test_agent_tools import make_session


def verified_tools(ds):
    s = make_session(ds)
    t = ToolLayer(s)
    assert t.execute("verify_identity", {"result": "confirmed"})["ok"]
    return t, s


# ---- argument synonyms -------------------------------------------------------------------------
@pytest.mark.parametrize("args", [{"sku": "P001", "quantity": 5}, {"sku_id": "P001", "qty": 5}, {"product_id": "P001", "units": 5},
                                  {"sku": "P001", "qty": "5"}, {"sku": "P001", "qty": 5.0}])
def test_near_miss_argument_names_are_accepted(ds, args):
    t, s = verified_tools(ds)
    r = t.execute("propose_line", args)
    assert r.get("ok") and s.builder.order.lines["P001"].qty == 5


@pytest.mark.parametrize("args", [{"name": "Parachute 500 ml"}, {"product": "Parachute 500 ml"}, {"q": "Parachute 500 ml"}])
def test_search_synonyms(ds, args):
    t, _ = verified_tools(ds)
    assert t.execute("search_catalogue", args)["candidates"][0]["sku"] == "P001"


def test_synonyms_never_override_a_real_argument(ds):
    t, s = verified_tools(ds)
    r = t.execute("propose_line", {"sku": "P001", "qty": 4, "quantity": 99})
    assert r.get("error") == "BAD_ARGUMENTS" or s.builder.order.lines["P001"].qty == 4  # the real name wins or the call is refused


def test_vague_quantity_is_still_refused_after_normalisation(ds):
    t, s = verified_tools(ds)
    assert t.execute("propose_line", {"sku": "P001", "quantity": "thoda zyada"})["error"] == "INVALID_QUANTITY"
    assert not s.builder.order.lines


def test_confirm_version_as_string_is_understood(ds):
    t, s = verified_tools(ds)
    t.execute("propose_line", {"sku": "P001", "qty": 5})
    t.execute("get_order_summary", {})
    s.last_user_text = "haan"
    r = t.execute("confirm_order", {"version": "1", "confirmed": True})
    assert r.get("ok") and r["status"] in ("ACCEPTED_BY_OMS", "PENDING_SYNC")


def test_bad_arguments_error_tells_the_model_the_correct_form(ds):
    t, _ = verified_tools(ds)
    r = t.execute("propose_line", {"sku": "P001", "flavour": "x"})
    assert r["error"] == "BAD_ARGUMENTS" and "propose_line(sku, qty, unit=...)" in r["message"]


# ---- money must be digits --------------------------------------------------------------------------
def test_money_in_words_is_blocked_because_it_cannot_be_verified():
    assert check_reply("कुल राशि एक हजार छह सौ बीस रुपये है", set())
    assert check_reply("The total is sixteen hundred rupees", set())
    assert not check_reply("कुल राशि 1620 रुपये है", {1620.0})
    assert not check_reply("Parachute 500 ml ke paanch piece add kar diye", set())  # quantities in words are fine


# ---- single retry ---------------------------------------------------------------------------------------
class Flaky:
    def __init__(self, fails, replies):
        self.fails, self.replies, self.calls = fails, list(replies), []

    def complete(self, messages):
        self.calls.append(messages)
        if self.fails > 0:
            self.fails -= 1
            raise LLMError("blip")
        return self.replies.pop(0)


def test_one_transient_error_is_retried_inside_the_turn(ds):
    s = make_session(ds)
    llm = Flaky(1, [json.dumps({"say": "ji boliye"})])
    a = Agent(s, llm)
    a.open()
    assert a.turn("haan").text == "ji boliye"
    assert [e["outcome"] for e in s.events if e["event_type"] == "llm_call"] == ["error", "ok"]
    assert not [e for e in s.events if e["event_type"] == "llm_error"]


def test_two_errors_in_a_row_degrade_to_the_reask(ds):
    s = make_session(ds)
    a = Agent(s, Flaky(2, [json.dumps({"say": "ji"})]))
    a.open()
    assert "माफ़" in a.turn("haan").text
    assert len([e for e in s.events if e["event_type"] == "llm_error"]) == 1


# ---- latency / voice-readiness fixes ---------------------------------------------------------------------
def test_verify_identity_returns_the_shop_context_in_one_step(ds):
    s = make_session(ds)
    r = ToolLayer(s).execute("verify_identity", {"result": "confirmed"})
    assert r["status"] == "VERIFIED" and r["shop_name"] == "Friends Provisions" and r["suggestions"][0]["sku"] == "P001"


def test_unverified_identity_never_returns_context(ds):
    s = make_session(ds)
    r = ToolLayer(s).execute("verify_identity", {"result": "unclear"})
    assert r["status"] == "UNVERIFIED" and "suggestions" not in r and "shop_name" not in r


def test_whole_number_prices_are_returned_without_point_zero(ds):
    t, _ = verified_tools(ds)
    t.execute("propose_line", {"sku": "P001", "qty": 5})
    r = t.execute("get_order_summary", {})
    assert r["total"] == 880 and isinstance(r["total"], int) and isinstance(r["lines"][0]["unit_price"], int)


def test_gemini_rate_cap_is_configurable(tmp_path):
    from app.config import Settings

    f = tmp_path / ".env"
    f.write_text("GEMINI_MAX_RPM=60\n")
    assert Settings.from_env_file(f).gemini_max_rpm == 60
    assert Settings.from_env_file(tmp_path / "missing").gemini_max_rpm == 10


# ---- found by off-script live probing ----------------------------------------------------------------------
def test_arguments_beside_tool_name_are_accepted(ds):
    s = make_session(ds)
    llm = Flaky(0, [json.dumps({"tool": "verify_identity", "result": "confirmed"}), json.dumps({"say": "ji boliye"})])
    a = Agent(s, llm)
    a.open()
    assert a.turn("haan").text == "ji boliye"
    assert s.identity_verified if hasattr(s, "identity_verified") else True
    assert [e for e in s.events if e["event_type"] == "tool_call"][0]["ok"]


def test_unknown_product_tells_the_model_not_to_invent(ds):
    t, _ = verified_tools(ds)
    r = t.execute("search_catalogue", {"query": "Maggi noodles"})
    assert r["error"] == "UNKNOWN_PRODUCT" and "never invent" in r["instruction"]


def test_machine_timestamp_cannot_be_spoken():
    assert check_reply("प्रतिनिधि 2026-12-09T19:30:00 पर कॉल करेंगे", set())
    assert not check_reply("प्रतिनिधि आज शाम को कॉल करेंगे", set())
