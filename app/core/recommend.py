"""Recommendations: overdue, in-stock, preferred-brand-first; one contextual cross-sell.

Note: history `days_since_last_order` is relative to the data snapshot, so `today` is
accepted for the future live-data path but not used to recompute it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from app.core.data import Dataset
from app.core.inventory import InventoryError, InventoryProvider

DUE_RATIO = 0.75  # a SKU is "due" once 75% of the purchase cycle has elapsed

CROSS_SELL_CANDIDATES = {
    "saffola gold replenishment": ["P006", "P007"],
    "parachute 200 ml to 500 ml trade-up": ["P001"],
    "livon / set wet personal care cross-sell": ["P012", "P013", "P014", "P015"],
    "saffola oats cross-sell": ["P009", "P010"],
}


@dataclass(frozen=True)
class Recommendation:
    sku: str
    suggested_qty: int
    reason: str
    stock_units: int


def suggest_quantity(last: int, avg: int, stock: int) -> int:
    """Blend of last and average quantity (round half up), at least 1, never above stock."""
    if stock <= 0:
        return 0
    base = max(1, math.floor((last + avg) / 2 + 0.5))
    return min(base, stock)


def _units(inv: InventoryProvider, distributor_id: str, sku: str) -> int:
    try:
        return inv.check(distributor_id, sku).units
    except InventoryError:
        return 0


def recommend(ds: Dataset, inv: InventoryProvider, retailer_id: str, today: date, max_items: int = 5) -> list[Recommendation]:
    if retailer_id not in ds.retailers or ds.is_dnc(retailer_id):
        return []
    r, pref = ds.retailers[retailer_id], ds.preferences[retailer_id]
    ranked = []
    for h in ds.history_for(retailer_id):
        ratio = h.days_since_last_order / pref.frequency_days
        if ratio < DUE_RATIO:
            continue
        units = _units(inv, r.distributor_id, h.sku)
        if units <= 0:
            continue
        preferred = ds.products[h.sku].brand in pref.brands
        rec = Recommendation(
            h.sku,
            suggest_quantity(h.last_order_qty, h.avg_monthly_qty, units),
            f"overdue: {h.days_since_last_order} days vs {pref.frequency_days}-day cycle",
            units,
        )
        ranked.append((0 if preferred else 1, -ratio, h.sku, rec))
    ranked.sort(key=lambda t: t[:3])
    return [t[3] for t in ranked[:max_items]]


def cross_sell(ds: Dataset, inv: InventoryProvider, retailer_id: str, already_in_order: set[str], today: date) -> Recommendation | None:
    """At most one relevant, in-stock suggestion; None when there is no clear opportunity."""
    if retailer_id not in ds.retailers or ds.is_dnc(retailer_id):
        return None
    pref, r = ds.preferences[retailer_id], ds.retailers[retailer_id]
    skus = CROSS_SELL_CANDIDATES.get(pref.cross_sell.strip().lower())
    if not skus:
        return None
    hist = {h.sku: h for h in ds.history_for(retailer_id)}
    ordered = [s for s in skus if s in hist] + [s for s in skus if s not in hist]
    for sku in ordered:
        if sku in already_in_order:
            continue
        units = _units(inv, r.distributor_id, sku)
        if units <= 0:
            continue
        h = hist.get(sku)
        qty = suggest_quantity(h.last_order_qty, h.avg_monthly_qty, units) if h else min(1, units)
        return Recommendation(sku, qty, f"cross-sell: {pref.cross_sell}", units)
    return None
