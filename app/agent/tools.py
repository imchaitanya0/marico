"""Tool layer: the only way the LLM touches data or orders. Every guarantee in
architecture.md section 6 is enforced here or in app/core, never in the prompt."""
from __future__ import annotations

import inspect
import time
from datetime import datetime

from app.agent.guards import is_explicit_yes
from app.agent.language import decide
from app.agent.session import CallSession, CallState, ConvState
from app.core.catalogue import search
from app.core.identity import IdentityNotVerified, IdentityStatus, full_context
from app.core.inventory import InventoryError
from app.core.oms import OutboxError
from app.core.order import OrderError, OrderStatus
from app.core.recommend import cross_sell, recommend
from app.core.tasks import TaskError


# Live models sometimes use a near-miss argument name. Accept the obvious synonyms instead of burning the turn's step budget.
_ALIASES = {
    "qty": ("quantity", "quantity_units", "units", "pieces", "count", "amount", "qty_units"),
    "sku": ("sku_id", "product_id", "id", "product_sku", "sku_code"),
    "query": ("name", "product", "product_name", "item", "search", "q", "text", "keyword", "search_query"),
    "details": ("description", "complaint", "insight", "note", "text", "message"),
    "reason": ("cause", "why"),
    "summary": ("details", "description", "notes"),
    "note": ("notes", "reason", "details", "message"),
    "result": ("status", "answer", "identity"),
    "language": ("lang", "target_language", "new_language"),
    "explicit_yes": ("confirmed", "yes", "explicit", "is_explicit_yes"),
}


def _normalise_args(fn, args: dict) -> dict:
    """Map synonym argument names onto the real ones (only when the real name is missing) and tidy numeric strings."""
    params = set(inspect.signature(fn).parameters)
    out = dict(args)
    for real, alts in _ALIASES.items():
        if real in params and real not in out:
            for alt in alts:
                if alt in out and alt not in params:
                    out[real] = out.pop(alt)
                    break
    if isinstance(out.get("qty"), str) and out["qty"].strip().isdigit():
        out["qty"] = int(out["qty"].strip())
    elif isinstance(out.get("qty"), float) and out["qty"].is_integer():
        out["qty"] = int(out["qty"])
    if isinstance(out.get("version"), str) and out["version"].strip().isdigit():
        out["version"] = int(out["version"].strip())
    return out


def _tidy(obj):
    """Whole-number floats become ints (880.0 -> 880) so the model and the text-to-speech never say "point zero"."""
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {k: _tidy(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_tidy(v) for v in obj]
    return obj


def _form(name: str, fn) -> str:
    parts = [p.name if p.default is inspect.Parameter.empty else f"{p.name}=..." for p in inspect.signature(fn).parameters.values()]
    return f"{name}({', '.join(parts)})"


def _product(p) -> dict:
    return {"sku": p.sku, "brand": p.brand, "name": p.name, "pack_size": p.pack_size, "billing_price": p.billing_price}


class ToolLayer:
    def __init__(self, session: CallSession):
        self.s = session
        self._tools = {
            f.__name__: f
            for f in (
                self.verify_identity, self.get_retailer_context, self.search_catalogue, self.check_stock,
                self.propose_line, self.update_line, self.remove_line, self.get_order_summary,
                self.confirm_order, self.suggest_cross_sell, self.create_callback, self.log_complaint,
                self.escalate_to_human, self.mark_do_not_call, self.log_market_insight,
                self.switch_language, self.end_call,
            )
        }

    # ---- dispatch -------------------------------------------------------
    def execute(self, name: str, args: dict | None) -> dict:
        s, args = self.s, args if isinstance(args, dict) else {}
        t0 = time.monotonic()
        if s.call_state is CallState.ENDED:
            result = {"error": "CALL_ENDED"}
        elif name not in self._tools:
            result = {"error": "UNKNOWN_TOOL", "tool": name}
        else:
            fn = self._tools[name]
            args = _normalise_args(fn, args)
            try:
                inspect.signature(fn).bind(**args)
            except TypeError as exc:
                result = {"error": "BAD_ARGUMENTS", "message": f"{exc}. Correct form: {_form(name, fn)}"}
            else:
                result = self._run(fn, args)
        result = _tidy(result)
        s.ground(result)
        s.emit("tool_call", tool=name, ok=bool(result.get("ok")), error=result.get("error"),
               latency_ms=round((time.monotonic() - t0) * 1000, 2))
        return result

    def _run(self, fn, args: dict) -> dict:
        try:
            return fn(**args)
        except OrderError as e:
            return {"error": e.code, "message": str(e), **e.details}
        except IdentityNotVerified:
            return {"error": "IDENTITY_NOT_VERIFIED"}
        except InventoryError as e:
            return {"error": "STOCK_UNAVAILABLE", "message": str(e)}
        except (TaskError, OutboxError) as e:
            return {"error": "TASK_ERROR" if isinstance(e, TaskError) else "OUTBOX_ERROR", "message": str(e)}

    def _need_identity(self) -> None:
        self.s.gate.require_verified()

    def _name(self, sku: str) -> str:
        p = self.s.ds.products.get(sku)
        return f"{p.name} {p.pack_size}" if p else sku

    # ---- identity -------------------------------------------------------
    def verify_identity(self, result: str) -> dict:
        s = self.s
        if result == "confirmed":
            s.gate.record_confirmed()
            if s.gate.status is IdentityStatus.VERIFIED:
                s.call_state, s.conv_state = CallState.IN_CONVERSATION, ConvState.DISCOVERY
                s.emit("identity_verified")
                # return the personalisation context in the same step: saves one model round trip (about 2-8 s on a live call)
                return {"ok": True, "status": "VERIFIED", **self.get_retailer_context()}
        elif result == "denied":
            s.gate.record_denied()
        elif result == "unclear":
            s.gate.record_unclear()
        else:
            return {"error": "BAD_ARGUMENTS", "message": "result must be confirmed|denied|unclear"}
        if s.gate.status is IdentityStatus.FAILED:
            s.wrap_up("WRONG_PERSON" if result == "denied" else "IDENTITY_UNCONFIRMED")
            s.emit("identity_failed", result=result)
            return {"ok": True, "status": "FAILED",
                    "instruction": "Apologise briefly and close the call. Disclose nothing about the shop or any orders."}
        return {"ok": True, "status": "UNVERIFIED", "instruction": "Ask once more, politely, whether this is the shop owner."}

    # ---- read tools -----------------------------------------------------
    def get_retailer_context(self) -> dict:
        s = self.s
        ctx = full_context(s.ds, s.gate, s.retailer_id)
        recs = recommend(s.ds, s.inventory, s.retailer_id, s.now.date())
        sample = recs[0].sku if recs else (ctx.history[0].sku if ctx.history else None)
        stock = {}
        if sample:
            chk = s.inventory.check(ctx.retailer.distributor_id, sample)
            stock = {"stock_source": chk.source, "stock_as_of": chk.as_of.isoformat(), "stock_stale": chk.stale}
        return {
            "ok": True, "shop_name": ctx.retailer.name, "city": ctx.retailer.city, "language": s.language,
            "preferred_brands": list(ctx.preference.brands),
            "suggestions": [
                {"sku": r.sku, "name": self._name(r.sku), "billing_price": s.ds.products[r.sku].billing_price,
                 "suggested_qty": r.suggested_qty, "reason": r.reason, "stock_units": r.stock_units}
                for r in recs
            ],
            "recent_orders": [
                {"sku": h.sku, "name": self._name(h.sku), "last_qty": h.last_order_qty, "days_since": h.days_since_last_order}
                for h in sorted(ctx.history, key=lambda h: h.days_since_last_order)[:5]
            ],
            **stock,
        }

    def search_catalogue(self, query: str) -> dict:
        found = search(self.s.ds, query)
        if not found:
            return {"error": "UNKNOWN_PRODUCT", "query": query,
                    "instruction": "We do not sell this product. Say so plainly; never invent packs, prices or availability. Offer a listed product or a representative."}
        return {"ok": True, "candidates": [_product(p) for p in found], "needs_clarification": len(found) > 1}

    def check_stock(self, sku: str) -> dict:
        self._need_identity()
        if sku not in self.s.ds.products:
            return {"error": "UNKNOWN_SKU", "sku": sku}
        chk = self.s.inventory.check(self.s.retailer.distributor_id, sku)
        return {"ok": True, "sku": sku, "name": self._name(sku), "units": chk.units, "source": chk.source,
                "as_of": chk.as_of.isoformat(), "stale": chk.stale, "reserved": chk.reserved}

    # ---- order tools ----------------------------------------------------
    def _line_result(self, line) -> dict:
        self.s.conv_state = ConvState.ORDER_BUILD
        return {"ok": True, "sku": line.sku, "name": self._name(line.sku), "qty": line.qty, "unit_price": line.unit_price,
                "line_value": line.line_value, "order_version": self.s.builder.order.version}

    def propose_line(self, sku: str, qty, unit: str | None = None) -> dict:
        self._need_identity()
        return self._line_result(self.s.builder.add_line(sku, qty, unit))

    def update_line(self, sku: str, qty, unit: str | None = None) -> dict:
        self._need_identity()
        return self._line_result(self.s.builder.update_line(sku, qty, unit))

    def remove_line(self, sku: str) -> dict:
        self._need_identity()
        self.s.builder.remove_line(sku)
        self.s.conv_state = ConvState.ORDER_BUILD
        return {"ok": True, "order_version": self.s.builder.order.version}

    def get_order_summary(self) -> dict:
        self._need_identity()
        s = self.s
        summ = s.builder.summary()
        if not summ.lines:
            return {"error": "EMPTY_ORDER"}
        s.read_back_version = summ.version
        s.conv_state = ConvState.READ_BACK
        return {"ok": True, "version": summ.version, "total": summ.total,
                "subject_to_distributor_confirmation": summ.subject_to_distributor_confirmation,
                "lines": [{"sku": l.sku, "name": self._name(l.sku), "qty": l.qty, "unit_price": l.unit_price,
                           "line_value": l.line_value} for l in summ.lines]}

    def confirm_order(self, version: int, explicit_yes: bool) -> dict:
        self._need_identity()
        s = self.s
        if s.read_back_version != version or version != s.builder.order.version:
            return {"error": "READBACK_REQUIRED", "message": "read the full current summary back, then ask for a yes"}
        if explicit_yes is not True or not is_explicit_yes(s.last_user_text):
            return {"error": "NOT_EXPLICIT", "message": "retailer has not given a clear yes to the full read-back"}
        order = s.builder.confirm(version, True)
        order = s.outbox.submit(order)
        s.conv_state = ConvState.CLOSING
        s.emit("order_submitted", order_id=order.order_id, status=order.status.value)
        hint = {
            OrderStatus.ACCEPTED_BY_OMS: "Say the order is captured and sent. Never say delivered or reserved.",
            OrderStatus.PENDING_SYNC: "Say the order is captured and will be sent shortly. Never say delivered or reserved.",
            OrderStatus.REJECTED_BY_OMS: "Say the order could not be placed and a representative will follow up.",
        }.get(order.status, "")
        return {"ok": True, "order_id": order.order_id, "status": order.status.value, "total": order.total,
                "subject_to_distributor_confirmation": order.subject_to_distributor_confirmation,
                "stock_as_of": order.stock_as_of.isoformat() if order.stock_as_of else None,
                "stock_reserved": False, "instruction": hint}

    def suggest_cross_sell(self) -> dict:
        self._need_identity()
        s = self.s
        if not s.builder.order.lines:
            return {"error": "NO_ORDER_YET"}
        if s.cross_sell_offered:
            return {"ok": True, "suggestion": None, "reason": "already offered once"}
        s.cross_sell_offered = True
        s.conv_state = ConvState.CROSS_SELL
        rec = cross_sell(s.ds, s.inventory, s.retailer_id, set(s.builder.order.lines), s.now.date())
        if rec is None:
            return {"ok": True, "suggestion": None, "reason": "no relevant in-stock opportunity"}
        return {"ok": True, "suggestion": {
            "sku": rec.sku, "name": self._name(rec.sku), "billing_price": s.ds.products[rec.sku].billing_price,
            "suggested_qty": rec.suggested_qty, "reason": rec.reason}}

    # ---- task tools (never touch the order) -----------------------------
    def create_callback(self, note: str = "", due_at: str | None = None) -> dict:
        s = self.s
        try:
            due = datetime.fromisoformat(due_at) if due_at else None
        except ValueError:
            return {"error": "BAD_ARGUMENTS", "message": "due_at must be ISO 8601"}
        t = s.tasks.create_callback(s.retailer_id, s.call_id, s.now, due, note)
        s.emit("task_created", task_type="CALLBACK", task_id=t.task_id)
        return {"ok": True, "task_id": t.task_id, "due_at": t.due_at.isoformat() if t.due_at else None}

    def log_complaint(self, details: str) -> dict:
        self._need_identity()
        s = self.s
        t = s.tasks.create_complaint(s.retailer_id, s.call_id, s.now, details)
        s.emit("task_created", task_type="COMPLAINT", task_id=t.task_id)
        return {"ok": True, "task_id": t.task_id, "due_at": t.due_at.isoformat() if t.due_at else None}

    def escalate_to_human(self, reason: str, summary: str = "") -> dict:
        s = self.s
        t = s.tasks.create_escalation(s.retailer_id, s.call_id, s.now, reason, summary)
        s.emit("task_created", task_type="ESCALATION", task_id=t.task_id)
        return {"ok": True, "task_id": t.task_id, "due_at": t.due_at.isoformat(),
                "instruction": "Tell the retailer a representative will call back; do not give a time earlier than due_at. Never read the timestamp aloud; say it naturally (e.g. today evening) or just say soon."}

    def mark_do_not_call(self) -> dict:
        s = self.s
        t = s.tasks.mark_dnc(s.retailer_id, s.call_id, s.now)
        if s.builder.status is OrderStatus.DRAFT:
            s.builder.cancel("do not call")
        s.wrap_up("DNC")
        s.emit("task_created", task_type="DNC", task_id=t.task_id)
        return {"ok": True, "task_id": t.task_id, "instruction": "Apologise, confirm you will not call again, and close."}

    def log_market_insight(self, details: str) -> dict:
        self._need_identity()
        s = self.s
        t = s.tasks.log_insight(s.retailer_id, s.call_id, s.now, details)
        s.emit("task_created", task_type="INSIGHT", task_id=t.task_id)
        return {"ok": True, "task_id": t.task_id}

    # ---- language / lifecycle ----------------------------------------------
    def switch_language(self, language: str) -> dict:
        s = self.s
        d = decide(language)
        s.language, s.language_decision = d.effective, d
        s.emit("language_switch", requested=d.requested, effective=d.effective, tier=d.tier.value)
        if d.effective != d.requested.strip().title():
            s.emit("language_fallback", requested=d.requested, effective=d.effective, tier=d.tier.value)
        return {"ok": True, "requested": d.requested, "effective": d.effective, "tier": d.tier.value,
                "confirm_key_numbers": d.confirm_key_numbers, "ask_consent": d.ask_consent,
                "offer_callback": d.offer_callback}

    def end_call(self, reason: str = "COMPLETED") -> dict:
        self.s.wrap_up(reason)
        return {"ok": True}
