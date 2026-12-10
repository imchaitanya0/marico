"""Per-call session: call and conversation lifecycles, identity gate, order builder, events
(architecture.md 13.5, 13.9). Lifecycles are connected by events, not shared flags."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Callable

from app.agent.language import Tier, decide
from app.core.data import Dataset
from app.core.eligibility import SuppressionList
from app.core.identity import IdentityGate
from app.core.inventory import InventoryProvider
from app.core.oms import Outbox
from app.core.order import OrderBuilder, OrderStatus
from app.core.tasks import TaskStore, TaskType


class CallState(str, Enum):
    CONNECTED = "CONNECTED"
    VERIFYING = "VERIFYING"
    IN_CONVERSATION = "IN_CONVERSATION"
    WRAP_UP = "WRAP_UP"
    ENDED = "ENDED"


class ConvState(str, Enum):
    GREETING = "GREETING"
    IDENTITY = "IDENTITY"
    DISCOVERY = "DISCOVERY"
    ORDER_BUILD = "ORDER_BUILD"
    CROSS_SELL = "CROSS_SELL"
    READ_BACK = "READ_BACK"
    CLOSING = "CLOSING"


class CallSession:
    def __init__(
        self,
        ds: Dataset,
        inventory: InventoryProvider,
        outbox: Outbox,
        tasks: TaskStore,
        suppression: SuppressionList,
        retailer_id: str,
        call_id: str,
        now: datetime,
        event_sink: Callable[[dict], None] | None = None,
    ):
        if retailer_id not in ds.retailers:
            raise ValueError(f"unknown retailer {retailer_id}")
        self.ds, self.inventory, self.outbox, self.tasks, self.suppression = ds, inventory, outbox, tasks, suppression
        self.retailer_id, self.call_id, self.now = retailer_id, call_id, now
        self.retailer = ds.retailers[retailer_id]
        self._sink = event_sink
        self.events: list[dict] = []
        self.gate = IdentityGate()
        self.builder: OrderBuilder | None = None
        self.end_reason: str | None = None
        self.pending_end_reason: str | None = None
        self.last_user_text = ""
        self.read_back_version: int | None = None
        self.cross_sell_offered = False
        self.grounded: set[float] = set()
        self.conv_state = ConvState.GREETING

        self.language_decision = decide(self.retailer.language)
        self.language = self.language_decision.effective
        if self.language_decision.tier is Tier.NONE:
            self.emit("language_fallback", requested=self.retailer.language, effective=self.language, tier="none")

        if ds.is_dnc(retailer_id) or suppression.is_dnc(retailer_id):
            self.call_state = CallState.ENDED
            self.end_reason = "BLOCKED_DNC"
            self.emit("call_ended", outcome="BLOCKED_DNC")
            return
        self.builder = OrderBuilder(ds, inventory, self.gate, retailer_id, call_id)
        self.call_state = CallState.VERIFYING
        self.conv_state = ConvState.IDENTITY

    # ---- events ---------------------------------------------------------
    def emit(self, event_type: str, **fields) -> dict:
        ev = {"call_id": self.call_id, "retailer_id": self.retailer_id, "event_type": event_type,
              "ts": self.now.isoformat(), **fields}
        self.events.append(ev)
        if self._sink:
            self._sink(ev)
        return ev

    def ground(self, obj) -> None:
        """Remember every number a tool returned, so replies can only quote those."""
        if isinstance(obj, bool):
            return
        if isinstance(obj, (int, float)):
            self.grounded.add(float(obj))
        elif isinstance(obj, dict):
            for v in obj.values():
                self.ground(v)
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                self.ground(v)

    # ---- lifecycle ------------------------------------------------------
    def wrap_up(self, reason: str) -> None:
        if self.call_state is CallState.ENDED:
            return
        self.call_state = CallState.WRAP_UP
        self.conv_state = ConvState.CLOSING
        self.pending_end_reason = self.pending_end_reason or reason

    def end(self, reason: str) -> None:
        """Terminal. An unconfirmed draft is cancelled, never committed."""
        if self.call_state is CallState.ENDED:
            return
        dropped_mid_order = False
        if self.builder is not None and self.builder.status is OrderStatus.DRAFT:
            dropped_mid_order = reason == "CALLER_HANGUP" and bool(self.builder.order.lines)
            self.builder.cancel(f"call ended: {reason}")
        if dropped_mid_order and not any(t.call_id == self.call_id and t.type is TaskType.CALLBACK for t in self.tasks.all()):
            # architecture 9 / 13.8: a dropped call goes to a callback; the half-built order is NOT committed
            t = self.tasks.create_callback(self.retailer_id, self.call_id, self.now, None, "call dropped mid-order; draft cancelled, nothing committed")
            self.emit("task_created", task_type="CALLBACK", task_id=t.task_id, cause="CALL_DROPPED")
        self.call_state = CallState.ENDED
        self.end_reason = reason
        self.emit("call_ended", outcome=reason)
