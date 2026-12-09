"""Inventory provider. The snapshot provider is NOT live stock: it always reports its
as_of date and staleness, and never claims a reservation (architecture.md 13.3)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from app.core.data import Dataset


class InventoryError(Exception):
    """No stock record could be obtained."""


@dataclass(frozen=True)
class StockCheck:
    distributor_id: str
    sku: str
    units: int
    source: str  # "snapshot" now; "live" for a real distributor system
    as_of: date
    stale: bool
    reserved: bool = False


class InventoryProvider(Protocol):
    def check(self, distributor_id: str, sku: str) -> StockCheck: ...


class SnapshotInventory:
    def __init__(self, ds: Dataset, today: date, max_age_days: int = 2):
        self._ds = ds
        self._today = today
        self._max_age = max_age_days

    def check(self, distributor_id: str, sku: str) -> StockCheck:
        rec = self._ds.stock.get((distributor_id, sku))
        if rec is None:
            raise InventoryError(f"no stock record for {distributor_id}/{sku}")
        stale = (self._today - rec.as_of).days > self._max_age
        return StockCheck(distributor_id, sku, rec.units, "snapshot", rec.as_of, stale, False)
