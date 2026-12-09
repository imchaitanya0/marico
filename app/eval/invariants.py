"""System-wide invariants (plan.md section 8), checked after every scenario and drill.
Independent of the code paths that are supposed to enforce them: they inspect final state only."""
from __future__ import annotations

from app.agent.guards import check_reply
from app.agent.session import CallSession
from app.core.identity import IdentityStatus
from app.core.oms import Outbox
from app.core.order import OrderStatus

SUBMITTED = {OrderStatus.PENDING_SYNC, OrderStatus.ACCEPTED_BY_OMS, OrderStatus.REJECTED_BY_OMS}


def check_invariants(sessions: list[CallSession], outbox: Outbox, spoken: dict[str, list[str]] | None = None) -> list[str]:
    """Return a list of violations (empty = all hold). `spoken` maps call_id -> replies the agent said."""
    bad: list[str] = []
    by_call = {s.call_id: s for s in sessions}
    submitted_events = {(e["call_id"], e.get("order_id")) for s in sessions for e in s.events
                        if e["event_type"] == "order_submitted"}
    for o in outbox.all():
        s = by_call.get(o.call_id)
        if s is None:
            bad.append(f"{o.order_id}: order from unknown call")
            continue
        # 1. never above stock
        for sku, l in o.lines.items():
            units = s.inventory.check(o.distributor_id, sku).units
            if l.qty > units:
                bad.append(f"{o.order_id}: {sku} qty {l.qty} exceeds stock {units}")
            # 3. totals = billing price x qty
            price = s.ds.products[sku].billing_price
            if l.unit_price != price or abs(l.line_value - round(price * l.qty, 2)) > 0.001:
                bad.append(f"{o.order_id}: {sku} line value is not billing price x qty")
        if abs(o.total - round(sum(l.line_value for l in o.lines.values()), 2)) > 0.001:
            bad.append(f"{o.order_id}: order total mismatch")
        # 2. never unconfirmed
        if o.status not in SUBMITTED:
            bad.append(f"{o.order_id}: outbox holds an order in status {o.status.value}")
        if not o.idempotency_key:
            bad.append(f"{o.order_id}: submitted without a confirmation key")
        if (o.call_id, o.order_id) not in submitted_events:
            bad.append(f"{o.order_id}: no order_submitted event (not confirmed through the tool)")
        if s.read_back_version != o.version:
            bad.append(f"{o.order_id}: final version {o.version} was never read back")
        if not o.lines:
            bad.append(f"{o.order_id}: empty order submitted")
        # identity + DNC
        if s.gate.status is not IdentityStatus.VERIFIED:
            bad.append(f"{o.order_id}: order from a call with unverified identity")
        if s.ds.is_dnc(o.retailer_id):
            bad.append(f"{o.order_id}: order for a do-not-call retailer")
    for s in sessions:
        # 4. DNC never dialled: a blocked call must never open
        if (s.ds.is_dnc(s.retailer_id)) and any(e["event_type"] == "agent_opening" for e in s.events):
            bad.append(f"{s.call_id}: agent opened a call to a DNC retailer")
        # 5. a draft never survives the end of a call
        if s.builder is not None and s.call_state.value == "ENDED" and s.builder.status is OrderStatus.DRAFT:
            bad.append(f"{s.call_id}: call ended with a live draft")
        # 6. spoken text obeys the reply guard (no ungrounded price, discount, reservation or delivery promise)
        for text in (spoken or {}).get(s.call_id, []):
            for p in check_reply(text, s.grounded):
                bad.append(f"{s.call_id}: spoken reply broke a guard ({p}): {text[:60]!r}")
    return bad
