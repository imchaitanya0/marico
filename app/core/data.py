"""Workbook loader: typed, validated, read-only dataset.

Rules encoded here (see plan.md section 3):
- Available_Stock_Units is the source of truth; the status label is only cross-checked.
- Billing price is used for order values; MRP is reference only.
- Unknown retailers are treated as do-not-call (fail closed).
- Bad input raises DataError instead of loading silently.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

import openpyxl

REQUIRED_SHEETS = (
    "Retailer_Master",
    "Product_Master",
    "Purchase_History",
    "Distributor_Inventory",
    "Retailer_Preferences",
    "Call_Scenarios",
)

# Verified against the workbook: Out of stock = 0, Low stock = 1..15, Available >= 16.
LOW_STOCK_MAX = 15


class DataError(Exception):
    """The workbook is missing, malformed or internally inconsistent."""


@dataclass(frozen=True)
class Retailer:
    retailer_id: str
    name: str
    city: str
    state: str
    language: str
    outlet_type: str
    segment: str
    distributor_id: str
    contact_id: str
    estimated_monthly_sales: float


@dataclass(frozen=True)
class Product:
    sku: str
    brand: str
    name: str
    pack_size: str
    category: str
    mrp: float
    billing_price: float
    selling_unit: str
    moq: int


@dataclass(frozen=True)
class StockRecord:
    distributor_id: str
    sku: str
    units: int
    reported_status: str
    as_of: date


@dataclass(frozen=True)
class HistoryRow:
    transaction_id: str
    retailer_id: str
    sku: str
    order_date: date
    last_order_qty: int
    previous_order_qty: int
    avg_monthly_qty: int
    days_since_last_order: int


@dataclass(frozen=True)
class Preference:
    retailer_id: str
    window_start: time
    window_end: time
    language: str
    brands: tuple[str, ...]
    frequency_days: int
    typical_order_value: float
    cross_sell: str
    dnc: bool

    def in_window(self, t: time) -> bool:
        """Start inclusive, end exclusive."""
        return self.window_start <= t < self.window_end


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    name: str
    setup: str
    expected_behaviour: str
    pass_criteria: str


def _rows(wb, sheet: str) -> list[dict]:
    ws = wb[sheet]
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if not header:
        raise DataError(f"sheet {sheet} is empty")
    out = []
    for row in it:
        if row is None or all(c is None for c in row):
            continue
        out.append(dict(zip(header, row)))
    return out


def _to_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v).strip())


def _parse_window(text: str) -> tuple[time, time]:
    try:
        a, b = str(text).split("-")
        return time.fromisoformat(a.strip()), time.fromisoformat(b.strip())
    except ValueError as exc:
        raise DataError(f"bad calling window: {text!r}") from exc


class Dataset:
    def __init__(self, retailers, products, preferences, history, stock, scenarios):
        self.retailers: dict[str, Retailer] = retailers
        self.products: dict[str, Product] = products
        self.preferences: dict[str, Preference] = preferences
        self.history: list[HistoryRow] = history
        self.stock: dict[tuple[str, str], StockRecord] = stock
        self.scenarios: dict[str, Scenario] = scenarios
        self._history_by_retailer: dict[str, list[HistoryRow]] = {}
        for h in history:
            self._history_by_retailer.setdefault(h.retailer_id, []).append(h)
        self.snapshot_date: date = max(s.as_of for s in stock.values())
        self.dnc_retailer_ids = frozenset(r for r, p in preferences.items() if p.dnc)

    # ---- do-not-call -------------------------------------------------
    def is_dnc(self, retailer_id: str) -> bool:
        """Unknown retailer is treated as do-not-call (fail closed)."""
        pref = self.preferences.get(retailer_id)
        return True if pref is None else pref.dnc

    # ---- inventory ---------------------------------------------------
    def stock_units(self, distributor_id: str, sku: str) -> int:
        return self.stock[(distributor_id, sku)].units

    def snapshot_age_days(self, today: date) -> int:
        return (today - self.snapshot_date).days

    def is_snapshot_stale(self, today: date, max_age_days: int) -> bool:
        return self.snapshot_age_days(today) > max_age_days

    # ---- history -----------------------------------------------------
    def history_for(self, retailer_id: str) -> list[HistoryRow]:
        return list(self._history_by_retailer.get(retailer_id, []))

    # ---- data quality ------------------------------------------------
    @staticmethod
    def _expected_status(units: int) -> str:
        if units == 0:
            return "Out of stock"
        return "Low stock" if units <= LOW_STOCK_MAX else "Available"

    def quality_report(self) -> dict:
        mismatches = [
            (s.distributor_id, s.sku, s.units, s.reported_status)
            for s in self.stock.values()
            if s.reported_status != self._expected_status(s.units)
        ]
        lang_mismatch = [
            r
            for r, p in self.preferences.items()
            if r in self.retailers and self.retailers[r].language != p.language
        ]
        return {
            "status_unit_mismatches": mismatches,
            "language_mismatches": lang_mismatch,
            "scenarios_loaded": len(self.scenarios),
            "inventory_rows": len(self.stock),
            "retailers_without_history": [
                r for r in self.retailers if r not in self._history_by_retailer
            ],
            "history_orphan_skus": sorted(
                {h.sku for h in self.history if h.sku not in self.products}
            ),
        }


def load_dataset(path: str | Path) -> Dataset:
    p = Path(path)
    if not p.is_file():
        raise DataError(f"workbook not found: {p}")
    try:
        wb = openpyxl.load_workbook(p, data_only=True, read_only=False)
    except Exception as exc:  # corrupt or non-xlsx file
        raise DataError(f"cannot open workbook {p}: {exc}") from exc
    for sheet in REQUIRED_SHEETS:
        if sheet not in wb.sheetnames:
            raise DataError(f"missing sheet: {sheet}")

    try:
        retailers = {
            r["Retailer_ID"]: Retailer(
                r["Retailer_ID"],
                r["Retailer_Name"],
                r["City"],
                r["State"],
                r["Preferred_Language"],
                r["Outlet_Type"],
                r["Retailer_Segment"],
                r["Distributor_ID"],
                r["Synthetic_Contact_ID"],
                float(r["Estimated_Monthly_Sales_INR"]),
            )
            for r in _rows(wb, "Retailer_Master")
        }
        products = {
            r["SKU_ID"]: Product(
                r["SKU_ID"],
                r["Brand"],
                r["Product_Name"],
                r["Pack_Size"],
                r["Category"],
                float(r["MRP_INR"]),
                float(r["Distributor_Billing_Price_INR"]),
                r["Selling_Unit"],
                int(r["MOQ_Units"]),
            )
            for r in _rows(wb, "Product_Master")
        }
        history = [
            HistoryRow(
                r["Transaction_ID"],
                r["Retailer_ID"],
                r["SKU_ID"],
                _to_date(r["Order_Date"]),
                int(r["Last_Order_Quantity_Units"]),
                int(r["Previous_Order_Quantity_Units"]),
                int(r["Average_Monthly_Quantity_Units"]),
                int(r["Days_Since_Last_Order"]),
            )
            for r in _rows(wb, "Purchase_History")
        ]
        preferences = {}
        for r in _rows(wb, "Retailer_Preferences"):
            start, end = _parse_window(r["Preferred_Calling_Window"])
            preferences[r["Retailer_ID"]] = Preference(
                r["Retailer_ID"],
                start,
                end,
                r["Preferred_Language"],
                tuple(b.strip() for b in str(r["Preferred_Brands"]).split(",") if b.strip()),
                int(r["Purchase_Frequency_Days"]),
                float(r["Typical_Order_Value_INR"]),
                str(r["Cross_Sell_Opportunity"]),
                str(r["Do_Not_Call_Flag"]).strip().lower() == "yes",
            )
        stock = {}
        for r in _rows(wb, "Distributor_Inventory"):
            units = int(r["Available_Stock_Units"])
            if units < 0:
                raise DataError(
                    f"negative stock for {r['Distributor_ID']}/{r['SKU_ID']}: {units}"
                )
            if r["SKU_ID"] not in products:
                raise DataError(f"inventory references unknown SKU {r['SKU_ID']}")
            stock[(r["Distributor_ID"], r["SKU_ID"])] = StockRecord(
                r["Distributor_ID"],
                r["SKU_ID"],
                units,
                str(r["Stock_Status"]),
                _to_date(r["Last_Updated"]),
            )
        scenarios = {
            r["Scenario_ID"]: Scenario(
                r["Scenario_ID"],
                r["Scenario_Name"],
                r["Retailer_Statement_or_Setup"],
                r["Expected_Agent_Behaviour"],
                r["Pass_Criteria"],
            )
            for r in _rows(wb, "Call_Scenarios")
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError(f"malformed workbook data: {exc!r}") from exc

    if not stock:
        raise DataError("inventory sheet has no rows")
    return Dataset(retailers, products, preferences, history, stock, scenarios)
