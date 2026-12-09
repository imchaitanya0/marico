"""OMS submission with idempotency keys, an outbox with retries, and persisted state
(architecture.md 13.4). The MockOMS can inject timeouts to prove retries never duplicate."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from app.core.order import Order, OrderStatus


class OMSTimeout(Exception):
    pass


class OutboxError(Exception):
    pass


@dataclass(frozen=True)
class OMSAck:
    ack_id: str | None
    accepted: bool
    reason: str | None = None


class OMSClient(Protocol):
    def submit(self, payload: dict, idempotency_key: str) -> OMSAck: ...


class MockOMS:
    def __init__(self):
        self.received: dict[str, dict] = {}
        self._acks: dict[str, str] = {}
        self.calls = 0
        self._mode: str | None = None
        self._times = 0

    def fail_next(self, mode: str | None, times: int = 1) -> None:
        self._mode, self._times = mode, (times if mode else 0)

    def _store(self, payload: dict, key: str) -> OMSAck:
        if key not in self.received:
            self.received[key] = payload
            self._acks[key] = f"ACK-{len(self.received):04d}"
        return OMSAck(self._acks[key], True)

    def submit(self, payload: dict, idempotency_key: str) -> OMSAck:
        self.calls += 1
        if self._mode and self._times > 0:
            self._times -= 1
            if self._mode == "timeout_before_accept":
                raise OMSTimeout("timeout before accept")
            if self._mode == "timeout_after_accept":
                self._store(payload, idempotency_key)
                raise OMSTimeout("timeout after accept")
            if self._mode == "reject":
                return OMSAck(None, False, "REJECTED_BY_OMS: validation failed")
        return self._store(payload, idempotency_key)


class Outbox:
    def __init__(
        self,
        oms: OMSClient,
        max_attempts: int = 3,
        path: str | Path | None = None,
        sleep: Callable[[float], None] = lambda s: None,
        store=None,
    ):
        """`store` (optional, e.g. DbOrderStore) persists every order change; `path` is the older JSON-file option."""
        self._oms, self._max, self._sleep = oms, max_attempts, sleep
        self._path = Path(path) if path else None
        self._store = store
        self._orders: dict[str, Order] = {}
        if store is not None:
            for o in store.load_all():
                self._orders[o.order_id] = o
        if self._path and self._path.is_file():
            for d in json.loads(self._path.read_text()).values():
                o = Order.from_dict(d)
                self._orders[o.order_id] = o

    def _save(self, order: Order | None = None) -> None:
        if self._store is not None:
            for o in ([order] if order else self._orders.values()):
                self._store.upsert(o)
        if self._path:
            self._path.write_text(json.dumps({k: o.to_dict() for k, o in self._orders.items()}))

    def all(self) -> list[Order]:
        return list(self._orders.values())

    def get(self, order_id: str) -> Order:
        return self._orders[order_id]

    def submit(self, order: Order) -> Order:
        if order.status in (OrderStatus.ACCEPTED_BY_OMS, OrderStatus.REJECTED_BY_OMS):
            return order  # already settled: never submit twice
        if order.status not in (OrderStatus.CONFIRMED, OrderStatus.PENDING_SYNC):
            raise OutboxError(f"cannot submit order in status {order.status.value}")
        order.status = OrderStatus.PENDING_SYNC
        self._orders[order.order_id] = order
        self._save(order)
        return self._attempt(order)

    def _attempt(self, order: Order) -> Order:
        for n in range(self._max):
            try:
                ack = self._oms.submit(order.to_dict(), order.idempotency_key)
            except OMSTimeout:
                self._sleep(min(2**n, 30))
                continue
            if ack.accepted:
                order.status, order.oms_ack_id = OrderStatus.ACCEPTED_BY_OMS, ack.ack_id
            else:
                order.status, order.oms_reason = OrderStatus.REJECTED_BY_OMS, ack.reason or "rejected"
            break
        self._save(order)
        return order

    def retry_pending(self) -> list[Order]:
        pending = [o for o in self._orders.values() if o.status is OrderStatus.PENDING_SYNC]
        return [self._attempt(o) for o in pending]
