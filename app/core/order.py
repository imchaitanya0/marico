"""Order lifecycle, validators and confirmation gate.

Only this module creates or changes an order. Stock, unit, price and identity rules are
enforced here in code; the LLM can only call these methods (architecture.md 6, 13.4, 13.5).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from app.core.data import Dataset
from app.core.identity import IdentityGate, IdentityNotVerified
from app.core.inventory import InventoryError, InventoryProvider, StockCheck

BOX_WORDS = {"box", "boxes", "carton", "cartons", "case", "cases", "dozen", "dozens", "bundle"}
GENERIC_UNITS = {"piece", "pieces", "pc", "pcs", "unit", "units", "pack", "packs"}
LITRE_WORDS = {"litre", "litres", "l", "ltr"}


class OrderStatus(str, Enum):
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"
    PENDING_SYNC = "PENDING_SYNC"
    ACCEPTED_BY_OMS = "ACCEPTED_BY_OMS"
    REJECTED_BY_OMS = "REJECTED_BY_OMS"
    CANCELLED = "CANCELLED"


class OrderError(Exception):
    def __init__(self, code: str, message: str = "", details: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class OrderLine:
    sku: str
    qty: int
    unit_price: float
    line_value: float


@dataclass(frozen=True)
class OrderSummary:
    version: int
    lines: tuple[OrderLine, ...]
    total: float
    subject_to_distributor_confirmation: bool


@dataclass
class Order:
    order_id: str
    call_id: str
    retailer_id: str
    distributor_id: str
    lines: dict[str, OrderLine] = field(default_factory=dict)
    version: int = 0
    status: OrderStatus = OrderStatus.DRAFT
    subject_to_distributor_confirmation: bool = False
    stock_as_of: date | None = None
    idempotency_key: str | None = None
    oms_ack_id: str | None = None
    oms_reason: str | None = None

    @property
    def total(self) -> float:
        return round(sum(l.line_value for l in self.lines.values()), 2)

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "call_id": self.call_id,
            "retailer_id": self.retailer_id,
            "distributor_id": self.distributor_id,
            "lines": [
                {"sku": l.sku, "qty": l.qty, "unit_price": l.unit_price, "line_value": l.line_value}
                for l in self.lines.values()
            ],
            "order_value": self.total,
            "confirmation_status": self.status.value,
            "status": self.status.value,
            "version": self.version,
            "subject_to_distributor_confirmation": self.subject_to_distributor_confirmation,
            "stock_as_of": self.stock_as_of.isoformat() if self.stock_as_of else None,
            "stock_reserved": False,  # snapshot stock is never reserved
            "idempotency_key": self.idempotency_key,
            "oms_ack_id": self.oms_ack_id,
            "oms_reason": self.oms_reason,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Order":
        lines = {
            l["sku"]: OrderLine(l["sku"], l["qty"], l["unit_price"], l["line_value"]) for l in d["lines"]
        }
        return cls(
            d["order_id"],
            d["call_id"],
            d["retailer_id"],
            d["distributor_id"],
            lines,
            d["version"],
            OrderStatus(d["status"]),
            d["subject_to_distributor_confirmation"],
            date.fromisoformat(d["stock_as_of"]) if d["stock_as_of"] else None,
            d["idempotency_key"],
            d.get("oms_ack_id"),
            d.get("oms_reason"),
        )


class OrderBuilder:
    def __init__(
        self,
        ds: Dataset,
        inventory: InventoryProvider,
        gate: IdentityGate,
        retailer_id: str,
        call_id: str,
        order_id: str | None = None,
    ):
        if retailer_id not in ds.retailers:
            raise OrderError("UNKNOWN_RETAILER", retailer_id)
        if ds.is_dnc(retailer_id):
            raise OrderError("DNC_BLOCKED", retailer_id)
        self._ds, self._inv, self._gate = ds, inventory, gate
        self._checks: dict[str, StockCheck] = {}
        self.order = Order(
            order_id or f"ORD-{uuid.uuid4().hex[:8]}",
            call_id,
            retailer_id,
            ds.retailers[retailer_id].distributor_id,
        )

    @property
    def status(self) -> OrderStatus:
        return self.order.status

    # ---- guards -------------------------------------------------------
    def _require_draft(self) -> None:
        if self.order.status is not OrderStatus.DRAFT:
            raise OrderError("NOT_DRAFT", self.order.status.value)

    def _require_identity(self) -> None:
        try:
            self._gate.require_verified()
        except IdentityNotVerified as exc:
            raise OrderError("IDENTITY_NOT_VERIFIED") from exc

    @staticmethod
    def _valid_qty(qty) -> int:
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise OrderError("INVALID_QUANTITY", repr(qty))
        return qty

    @staticmethod
    def _check_unit(product, unit) -> None:
        if unit is None:
            return
        u = str(unit).strip().lower()
        accepted = GENERIC_UNITS | {product.selling_unit.lower()}
        if product.selling_unit == "1-litre pack":
            accepted |= LITRE_WORDS  # README: Saffola Gold 10 litres = 10 one-litre units
        if u in BOX_WORDS or u not in accepted:
            raise OrderError("UNIT_CLARIFICATION_REQUIRED", f"{unit!r} for {product.sku}")

    def _stock(self, sku: str) -> StockCheck:
        try:
            return self._inv.check(self.order.distributor_id, sku)
        except InventoryError as exc:
            raise OrderError("STOCK_UNAVAILABLE", sku) from exc

    def _validated_line(self, sku: str, qty, unit) -> tuple[OrderLine, StockCheck]:
        product = self._ds.products.get(sku)
        if product is None:
            raise OrderError("UNKNOWN_SKU", sku)
        qty = self._valid_qty(qty)
        self._check_unit(product, unit)
        if qty < product.moq:
            raise OrderError("BELOW_MOQ", sku, {"moq": product.moq})
        chk = self._stock(sku)
        if qty > chk.units:
            raise OrderError("EXCEEDS_STOCK", sku, {"available": chk.units, "requested": qty})
        return OrderLine(sku, qty, product.billing_price, round(qty * product.billing_price, 2)), chk

    # ---- mutations ----------------------------------------------------
    def add_line(self, sku: str, qty, unit: str | None = None) -> OrderLine:
        self._require_draft()
        self._require_identity()
        if sku in self.order.lines:
            raise OrderError("DUPLICATE_LINE", sku)
        line, chk = self._validated_line(sku, qty, unit)
        self.order.lines[sku] = line
        self._checks[sku] = chk
        self.order.version += 1
        return line

    def update_line(self, sku: str, qty, unit: str | None = None) -> OrderLine:
        self._require_draft()
        self._require_identity()
        if sku not in self.order.lines:
            raise OrderError("NO_SUCH_LINE", sku)
        line, chk = self._validated_line(sku, qty, unit)
        self.order.lines[sku] = line
        self._checks[sku] = chk
        self.order.version += 1
        return line

    def remove_line(self, sku: str) -> None:
        self._require_draft()
        self._require_identity()
        if sku not in self.order.lines:
            raise OrderError("NO_SUCH_LINE", sku)
        del self.order.lines[sku]
        self._checks.pop(sku, None)
        self.order.version += 1

    def cancel(self, reason: str = "") -> None:
        self._require_draft()
        self.order.status = OrderStatus.CANCELLED
        self.order.oms_reason = reason or None

    # ---- read ---------------------------------------------------------
    def summary(self) -> OrderSummary:
        return OrderSummary(
            self.order.version,
            tuple(self.order.lines.values()),
            self.order.total,
            any(c.stale for c in self._checks.values()),
        )

    # ---- confirmation -------------------------------------------------
    def confirm(self, version: int, explicit_yes: bool) -> Order:
        self._require_draft()
        self._require_identity()
        if version != self.order.version:
            raise OrderError("STALE_VERSION", f"read-back v{version}, order is v{self.order.version}")
        if explicit_yes is not True:
            raise OrderError("NOT_EXPLICIT")
        if not self.order.lines:
            raise OrderError("EMPTY_ORDER")
        # Consistency re-check against the provider (snapshot or live). For a snapshot this
        # is NOT live validation; the order is flagged for distributor confirmation instead.
        fresh: dict[str, StockCheck] = {}
        for sku, line in self.order.lines.items():
            chk = self._stock(sku)
            if line.qty > chk.units:
                raise OrderError("EXCEEDS_STOCK", sku, {"available": chk.units, "requested": line.qty})
            fresh[sku] = chk
        self._checks = fresh
        self.order.subject_to_distributor_confirmation = any(c.stale for c in fresh.values())
        self.order.stock_as_of = min(c.as_of for c in fresh.values())
        self.order.idempotency_key = f"{self.order.call_id}:{self.order.order_id}:v{self.order.version}"
        self.order.status = OrderStatus.CONFIRMED
        return self.order
