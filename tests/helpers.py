"""Shared test doubles."""
from datetime import date

from app.core.inventory import StockCheck

TODAY = date(2026, 12, 9)


class FakeInventory:
    """Inventory whose units can be changed mid-test. Falls back to the dataset snapshot."""

    def __init__(self, ds, overrides=None, as_of=date(2026, 11, 20), stale=True):
        self.ds = ds
        self.overrides = dict(overrides or {})
        self.as_of = as_of
        self.stale = stale

    def set(self, distributor_id, sku, units):
        self.overrides[(distributor_id, sku)] = units

    def check(self, distributor_id, sku):
        units = self.overrides.get((distributor_id, sku))
        if units is None:
            units = self.ds.stock_units(distributor_id, sku)
        return StockCheck(distributor_id, sku, units, "snapshot", self.as_of, self.stale, False)
