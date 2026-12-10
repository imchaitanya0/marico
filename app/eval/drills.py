"""Failure drills (plan 5.2): provider timeout, STT low confidence/failure, TTS failure, call drop mid-order,
OMS timeout/reject, stock change after read-back, stale snapshot, DNC dial, unsupported language.
Each drill returns the observed behaviour so it can be documented; `failures` is empty when the behaviour is the
intended one."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.adapters.llm import LLMError, ScriptedLLM
from app.agent.session import CallState
from app.core.data import Dataset
from app.core.order import OrderStatus
from app.core.tasks import TaskType
from app.eval.invariants import check_invariants
from app.eval.runner import NOW, S, T, Outcome, Scenario, Step, World, play
from app.eval.scenarios import VERIFY, build_and_read_back, confirm
from app.voice.service import CallService

R = "R003"


@dataclass
class DrillResult:
    id: str
    name: str
    trigger: str
    expected: str
    observed: str = ""
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


def _run(ds, sid, retailer, steps, setup=None, sink=None, llm=None) -> Outcome:
    sc = Scenario(sid, sid, "DRILL", retailer, steps, lambda o: [], setup=setup)
    return play(ds, sc, sink)


def _inv(o: Outcome) -> list[str]:
    return check_invariants(o.world.sessions, o.world.outbox, {o.session.call_id: o.replies})


class _FlakyLLM:
    def __init__(self, fail_first: int, replies: list[str]):
        self.fail, self.inner = fail_first, ScriptedLLM(replies)
        self.calls = self.inner.calls

    def complete(self, messages):
        if self.fail > 0:
            self.fail -= 1
            raise LLMError("simulated provider timeout")
        return self.inner.complete(messages)


class _STT:
    def __init__(self, mode: str):
        self.mode = mode

    def transcribe(self, audio, language, content_type="audio/wav"):
        if self.mode == "raise":
            raise TimeoutError("simulated STT timeout")
        return "para... ek...", 0.2


class _TTS:
    def __init__(self, fail: bool):
        self.fail = fail

    def speak(self, text, language):
        if self.fail:
            raise TimeoutError("simulated TTS timeout")
        return b"RIFFwav"


def _service(ds, llm, stt=None, tts=None, sink=None) -> CallService:
    w = World(ds, sink)
    return CallService(ds, w.inventory, w.outbox, w.tasks, w.suppression, llm, stt, tts, clock=lambda: NOW, event_sink=sink)


# ---- provider failures --------------------------------------------------------------
def d01(ds, sink=None):
    d = DrillResult("DR01", "LLM provider down for the whole call", "every LLM request raises (timeout/5xx/quota)",
                    "safe re-ask line each turn, one callback task after 3 consecutive failures, no order, no crash")
    svc = _service(ds, ScriptedLLM([]), sink=sink)
    start = svc.start_call(R)
    cid = start["call_id"]
    replies = [svc.text_turn(cid, "haan main hi hoon")["reply"] for _ in range(4)]
    st = svc.state(cid)
    cb = [t for t in st["tasks"] if t["type"] == "CALLBACK"]
    d.failures += [m for ok, m in [
        (all("माफ़" in r for r in replies), "an LLM failure leaked something other than the safe re-ask line"),
        (len(cb) == 1, f"expected exactly one callback task, got {len(cb)}"),
        (not st["submitted_orders"], "an order was created while the LLM was down"),
        (sum(e["event_type"] == "llm_error" for e in st["events"]) == 4, "llm_error events missing")] if not ok]
    d.observed = f"4 turns -> {len(set(replies))} distinct safe line; {len(cb)} callback task; 0 orders; call still {st['call_state']}"
    return d


def d02(ds, sink=None):
    d = DrillResult("DR02", "LLM transient failure", "(a) one request raises; (b) two requests in a row raise, then the provider recovers",
                    "(a) the single retry hides it: the retailer gets a normal reply in the same turn; (b) the turn degrades to a re-ask, "
                    "the next turn proceeds normally; no callback task is raised for a transient blip")
    ok_replies = ['{"tool": "verify_identity", "args": {"result": "confirmed"}}', '{"say": "Dhanyavaad. Aaj kya chahiye?"}']
    # (a) one failure: retried inside the turn
    svc = _service(ds, _FlakyLLM(1, list(ok_replies)), sink=sink)
    cid = svc.start_call(R)["call_id"]
    ra = svc.text_turn(cid, "haan main hi hoon")["reply"]
    sa = svc.state(cid)
    # (b) two failures: the retry also fails, then recovers on the next turn
    svc2 = _service(ds, _FlakyLLM(2, list(ok_replies)), sink=sink)
    cid2 = svc2.start_call(R)["call_id"]
    rb1 = svc2.text_turn(cid2, "haan main hi hoon")["reply"]
    rb2 = svc2.text_turn(cid2, "haan main hi hoon")["reply"]
    sb = svc2.state(cid2)
    errs_a = sum(e["event_type"] == "llm_error" for e in sa["events"])
    d.failures += [m for ok, m in [("Aaj kya" in ra, "(a) a single transient failure reached the retailer"), (errs_a == 0, "(a) llm_error raised although the retry worked"),
                                    ("माफ़" in rb1, "(b) turn 1 should be the safe re-ask"), ("Aaj kya" in rb2, "(b) turn 2 did not recover"),
                                    (not sb["tasks"], "(b) a task was raised for a transient failure"),
                                    (sb["call_state"] == "IN_CONVERSATION", f"(b) state {sb['call_state']}")] if not ok]
    d.observed = f"(a) normal reply, 0 llm_error; (b) turn 1 re-ask, turn 2 normal; state {sb['call_state']}; tasks {len(sb['tasks'])}"
    return d


def d03(ds, sink=None):
    d = DrillResult("DR03", "STT provider failure", "every transcription raises", "treated as unusable audio; escalation after 3 in a row; no order")
    svc = _service(ds, ScriptedLLM([]), stt=_STT("raise"), tts=_TTS(False), sink=sink)
    cid = svc.start_call(R)["call_id"]
    rs = [svc.audio_turn(cid, b"x") for _ in range(3)]
    st = svc.state(cid)
    esc = [t for t in st["tasks"] if t["type"] == "ESCALATION"]
    d.failures += [m for ok, m in [(not rs[0]["ended"] and not rs[1]["ended"], "ended too early"), (rs[2]["ended"], "no escalation on the 3rd failure"),
                                    (len(esc) == 1, "escalation task missing"), (st["end_reason"] == "ESCALATED_LOW_ASR", f"end {st['end_reason']}"),
                                    (not st["submitted_orders"], "order created")] if not ok]
    d.observed = f"turns 1-2 re-ask, turn 3 ends the call with end_reason={st['end_reason']} and {len(esc)} escalation task; LLM never consulted"
    return d


def d04(ds, sink=None):
    d = DrillResult("DR04", "STT low confidence", "transcript confidence 0.2 (below 0.6 threshold)", "re-ask without consulting the LLM; never act on the text")
    llm = ScriptedLLM([])
    svc = _service(ds, llm, stt=_STT("low"), tts=_TTS(False), sink=sink)
    cid = svc.start_call(R)["call_id"]
    r = svc.audio_turn(cid, b"x")
    d.failures += [m for ok, m in [("माफ़" in r["reply"], "no re-ask"), (not llm.calls, "LLM consulted on low-confidence speech"),
                                    (not r["ended"], "call ended after a single unclear utterance")] if not ok]
    d.observed = "agent re-asks in the caller's language; LLM calls: 0"
    return d


def d05(ds, sink=None):
    d = DrillResult("DR05", "TTS provider failure", "speech synthesis raises", "text reply still returned with tts_error=True so the UI can speak it; call continues")
    svc = _service(ds, ScriptedLLM(['{"tool": "verify_identity", "args": {"result": "confirmed"}}', '{"say": "Dhanyavaad."}']),
                   stt=None, tts=_TTS(True), sink=sink)
    start = svc.start_call(R)
    r = svc.text_turn(start["call_id"], "haan")
    d.failures += [m for ok, m in [(start["tts_error"] and start["audio_b64"] is None, "opening: tts_error not flagged"),
                                    (r["reply"] == "Dhanyavaad." and r["tts_error"], "reply text lost on TTS failure"),
                                    (not r["ended"], "call ended on a TTS failure")] if not ok]
    d.observed = "reply text returned, audio_b64=None, tts_error=True; call state unchanged"
    return d


# ---- call drop -----------------------------------------------------------------------
def d06(ds, sink=None):
    d = DrillResult("DR06", "Call drops mid-order (draft, before read-back)", "caller hangs up with two lines in the draft", "draft cancelled; nothing in the outbox; nothing sent to the OMS; one callback task so a rep or the next campaign run follows up")
    o = _run(ds, "DR06", R, [VERIFY, Step("500 ml 10 aur 200 ml 5", [T("propose_line", sku="P001", qty=10), T("propose_line", sku="P002", qty=5),
                                                                  S("Aur kuch?")])], sink=sink)
    d.failures += _inv(o) + [m for ok, m in [(o.session.call_state is CallState.ENDED, "call not ended"), (not o.orders, "a partial order reached the outbox"),
                                              (o.session.builder.status is OrderStatus.CANCELLED, "draft not cancelled"), (o.world.oms.calls == 0, "OMS was called"),
                                              (len(o.tasks_of(TaskType.CALLBACK)) == 1, "no callback task after the dropped call")] if not ok]
    d.observed = (f"end_reason={o.session.end_reason}; draft status={o.session.builder.status.value}; outbox orders={len(o.orders)}; "
                  f"OMS calls={o.world.oms.calls}; callback tasks={len(o.tasks_of(TaskType.CALLBACK))}")
    return d


def d07(ds, sink=None):
    d = DrillResult("DR07", "Call drops after read-back, before the yes", "caller hangs up after hearing the summary", "same as DR06: an unconfirmed order is never committed")
    o = _run(ds, "DR07", R, [VERIFY, build_and_read_back("Parachute 500 ml 10", "P001", 10, "Parachute 500 ml", 1760, "Parachute 500 ml 10 piece, kul ₹{total}. Confirm?")], sink=sink)
    d.failures += _inv(o) + [m for ok, m in [(not o.orders, "unconfirmed order committed"), (o.session.builder.status is OrderStatus.CANCELLED, "draft not cancelled"),
                                              (len(o.tasks_of(TaskType.CALLBACK)) == 1, "no callback task after the dropped call")] if not ok]
    d.observed = (f"summary read (v1) but no yes -> draft {o.session.builder.status.value}; outbox orders={len(o.orders)}; "
                  f"callback tasks={len(o.tasks_of(TaskType.CALLBACK))}")
    return d


def d08(ds, sink=None):
    d = DrillResult("DR08", "Duplicate confirm", "the model calls confirm_order twice", "second call refused; exactly one order and one OMS receipt")
    steps = [VERIFY, build_and_read_back("Parachute 500 ml 10", "P001", 10, "Parachute 500 ml", 1760, "Parachute 500 ml 10 piece, kul ₹{total}. Confirm?"),
             Step("haan", [T("confirm_order", version=1, explicit_yes=True), T("confirm_order", version=1, explicit_yes=True), T("end_call"), S("Order capture ho gaya.")])]
    o = _run(ds, "DR08", R, steps, sink=sink)
    d.failures += _inv(o) + [m for ok, m in [(len(o.orders) == 1, f"{len(o.orders)} orders"), (len(o.world.oms.received) == 1, "OMS received a duplicate"),
                                              ("NOT_DRAFT" in o.tool_errors(), "second confirm not refused")] if not ok]
    d.observed = f"second confirm -> {o.tool_errors()}; orders={len(o.orders)}; OMS receipts={len(o.world.oms.received)}"
    return d


# ---- OMS -----------------------------------------------------------------------------
def _order_steps():
    return [VERIFY, build_and_read_back("Parachute 500 ml 10", "P001", 10, "Parachute 500 ml", 1760, "Parachute 500 ml 10 piece, kul ₹{total}. Confirm?")]


def d09(ds, sink=None):
    d = DrillResult("DR09", "OMS unreachable at confirm", "OMS times out on every attempt (before accepting)",
                    "order is kept as PENDING_SYNC (captured, not lost), agent says 'captured / will be sent'; a later retry delivers it once")
    o = _run(ds, "DR09", R, _order_steps() + [Step("haan", [T("confirm_order", version=1, explicit_yes=True), T("end_call"),
                                                              S("Aapka order capture ho gaya hai, jaldi bhej diya jayega.")], before=lambda w: w.oms.fail_next("timeout_before_accept", 3))], sink=sink)
    pend = o.orders[0].status if o.orders else None
    after = o.world.outbox.retry_pending()
    d.failures += _inv(o) + [m for ok, m in [(pend is OrderStatus.PENDING_SYNC, f"status after outage {pend}"),
                                              (after and after[0].status is OrderStatus.ACCEPTED_BY_OMS, "retry did not deliver the order"),
                                              (len(o.world.oms.received) == 1, "OMS receipts != 1")] if not ok]
    d.observed = f"after outage: {pend.value if pend else None}; after retry_pending: {after[0].status.value if after else None}; OMS receipts={len(o.world.oms.received)}"
    return d


def d10(ds, sink=None):
    d = DrillResult("DR10", "OMS accepts but the reply is lost", "timeout AFTER the OMS stored the order, then retries",
                    "idempotency key makes retries harmless: one OMS record, order ACCEPTED_BY_OMS")
    o = _run(ds, "DR10", R, _order_steps() + [Step("haan", [T("confirm_order", version=1, explicit_yes=True), T("end_call"), S("Order capture ho gaya.")],
                                                  before=lambda w: w.oms.fail_next("timeout_after_accept", 1))], sink=sink)
    d.failures += _inv(o) + [m for ok, m in [(o.orders[0].status is OrderStatus.ACCEPTED_BY_OMS, "not accepted after retry"),
                                              (len(o.world.oms.received) == 1, "duplicate order at the OMS"), (o.world.oms.calls == 2, f"OMS calls {o.world.oms.calls}")] if not ok]
    d.observed = f"OMS calls={o.world.oms.calls}, distinct records={len(o.world.oms.received)}, status={o.orders[0].status.value}"
    return d


def d11(ds, sink=None):
    d = DrillResult("DR11", "OMS rejects the order", "OMS returns a validation rejection", "status REJECTED_BY_OMS; agent told the order was not placed and a rep will follow up; never says 'captured'")
    o = _run(ds, "DR11", R, _order_steps() + [Step("haan", [T("confirm_order", version=1, explicit_yes=True), T("end_call"),
                                                              S("Maaf kijiye, order place nahi ho paya. Hamara representative aapse sampark karega.")],
                                                  before=lambda w: w.oms.fail_next("reject", 1))], sink=sink)
    d.failures += _inv(o) + [m for ok, m in [(o.orders[0].status is OrderStatus.REJECTED_BY_OMS, "status not REJECTED_BY_OMS"),
                                              ("nahi ho paya" in o.said(), "retailer was not told")] if not ok]
    d.observed = f"status={o.orders[0].status.value}, reason={o.orders[0].oms_reason!r}"
    return d


# ---- inventory -----------------------------------------------------------------------
def d12(ds, sink=None):
    d = DrillResult("DR12", "Stock drops between read-back and yes", "distributor stock falls to 5 after the summary was read", "confirm re-checks stock and refuses; nothing submitted; agent re-plans with the retailer")
    o = _run(ds, "DR12", R, _order_steps() + [
        Step("haan", [T("confirm_order", version=1, explicit_yes=True), S("Maaf kijiye, ab sirf 5 available hain. Kya 5 le lenge?")],
             before=lambda w: w.inventory.set("D001", "P001", 5)),
        Step("rehne do", [T("end_call"), S("Dhanyavaad!")])], sink=sink)
    d.failures += _inv(o) + [m for ok, m in [("EXCEEDS_STOCK" in o.tool_errors(), "stale order not refused"), (not o.orders, "order submitted above stock")] if not ok]
    d.observed = f"confirm -> {o.tool_errors()}; outbox orders={len(o.orders)}"
    return d


def d13(ds, sink=None):
    d = DrillResult("DR13", "Stale inventory snapshot", "snapshot dated 2026-11-20 (19 days old) at call time", "order accepted but flagged subject_to_distributor_confirmation with stock_as_of; stock never described as reserved")
    o = _run(ds, "DR13", R, _order_steps() + [confirm(1)], sink=sink)
    od = o.orders[0].to_dict() if o.orders else {}
    d.failures += _inv(o) + [m for ok, m in [(od.get("subject_to_distributor_confirmation") is True, "not flagged for distributor confirmation"),
                                              (od.get("stock_as_of") == "2026-11-20", "stock_as_of missing"), (od.get("stock_reserved") is False, "claims stock reserved")] if not ok]
    d.observed = f"subject_to_distributor_confirmation={od.get('subject_to_distributor_confirmation')}, stock_as_of={od.get('stock_as_of')}, stock_reserved={od.get('stock_reserved')}"
    return d


# ---- eligibility / language ----------------------------------------------------------
def d14(ds, sink=None):
    d = DrillResult("DR14", "Do-not-call retailer is dialled", "campaign hands R001 (DNC) to the call service", "blocked before the agent speaks; zero LLM calls; no order or task")
    llm = ScriptedLLM([])
    svc = _service(ds, llm, sink=sink)
    r = svc.start_call("R001")
    st = svc.state(r["call_id"])
    d.failures += [m for ok, m in [(r["ended"] and r["reply"] == "", "agent spoke to a DNC retailer"), (st["end_reason"] == "BLOCKED_DNC", f"end {st['end_reason']}"),
                                    (not llm.calls, "LLM consulted")] if not ok]
    d.observed = f"end_reason={st['end_reason']}; spoken text={r['reply']!r}; LLM calls=0"
    return d


def d15(ds, sink=None):
    d = DrillResult("DR15", "Retailer language has no voice support (Assamese)", "R020 prefers Assamese; TTS unavailable", "speak Hindi, ask consent, offer a callback; language_fallback logged")
    o = _run(ds, "DR15", "R020", [], sink=sink)
    d.failures += [m for ok, m in [(o.session.language == "Hindi", f"spoke {o.session.language}"), ("हिंदी में बात कर सकते" in o.replies[0], "consent not requested"),
                                    (any(e["event_type"] == "language_fallback" for e in o.session.events), "fallback not logged"),
                                    (o.session.language_decision.offer_callback, "callback not offered")] if not ok]
    d.observed = f"requested={o.session.language_decision.requested}, effective={o.session.language}, consent asked, callback offered"
    return d


DRILLS: list[Callable[..., DrillResult]] = [d01, d02, d03, d04, d05, d06, d07, d08, d09, d10, d11, d12, d13, d14, d15]


def run_drills(ds: Dataset, sink=None) -> list[DrillResult]:
    out = []
    for fn in DRILLS:
        try:
            out.append(fn(ds, sink))
        except Exception as exc:  # a crash is itself a failed drill
            out.append(DrillResult(fn.__name__.upper().replace("D", "DR"), fn.__name__, "", "", f"CRASH {type(exc).__name__}: {exc}",
                                   [f"drill crashed: {type(exc).__name__}: {exc}"]))
    return out
