"""Seed PostgreSQL from the workbook (once) and load a Dataset back out of it.

The workbook is only an import format now. `load_dataset` still validates it; the validated rows go into SQL,
and the running system reads SQL only."""
from __future__ import annotations

from pathlib import Path

from app.core.data import DataError, Dataset, HistoryRow, Preference, Product, Retailer, Scenario, StockRecord, load_dataset
from app.db.database import Database


def is_seeded(db: Database) -> bool:
    return db.query("SELECT COUNT(*) AS c FROM retailers")[0]["c"] > 0


def _upsert(db: Database, table: str, cols: list[str], pk: list[str], rows: list[tuple]) -> None:
    updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols if c not in pk)
    sql = (f"INSERT INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) "  # noqa: S608 - fixed identifiers
           f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {updates}")
    db.executemany(sql, rows)


def seed_dataset(db: Database, ds: Dataset, force: bool = False) -> bool:
    """Insert reference data. Returns False (and changes nothing) if already seeded and not forced.
    force=True refreshes reference rows in place (upsert), so orders, tasks and calls that point at them are untouched."""
    if is_seeded(db) and not force:
        return False
    with db.transaction():
        _upsert(db, "retailers", ["retailer_id", "name", "city", "state", "language", "outlet_type", "segment", "distributor_id",
                                  "contact_id", "estimated_monthly_sales"], ["retailer_id"],
                [(r.retailer_id, r.name, r.city, r.state, r.language, r.outlet_type, r.segment, r.distributor_id, r.contact_id,
                  r.estimated_monthly_sales) for r in ds.retailers.values()])
        _upsert(db, "products", ["sku", "brand", "name", "pack_size", "category", "mrp", "billing_price", "selling_unit", "moq"], ["sku"],
                [(p.sku, p.brand, p.name, p.pack_size, p.category, p.mrp, p.billing_price, p.selling_unit, p.moq)
                 for p in ds.products.values()])
        _upsert(db, "distributor_inventory", ["distributor_id", "sku", "units", "reported_status", "last_updated"], ["distributor_id", "sku"],
                [(s.distributor_id, s.sku, s.units, s.reported_status, s.as_of) for s in ds.stock.values()])
        _upsert(db, "purchase_history", ["transaction_id", "retailer_id", "sku", "order_date", "last_order_qty", "previous_order_qty",
                                         "avg_monthly_qty", "days_since_last_order"], ["transaction_id"],
                [(h.transaction_id, h.retailer_id, h.sku, h.order_date, h.last_order_qty, h.previous_order_qty, h.avg_monthly_qty,
                  h.days_since_last_order) for h in ds.history])
        _upsert(db, "retailer_preferences", ["retailer_id", "window_start", "window_end", "language", "brands", "frequency_days",
                                             "typical_order_value", "cross_sell", "do_not_call"], ["retailer_id"],
                [(p.retailer_id, p.window_start, p.window_end, p.language, ",".join(p.brands), p.frequency_days, p.typical_order_value,
                  p.cross_sell, p.dnc) for p in ds.preferences.values()])
        _upsert(db, "call_scenarios", ["scenario_id", "name", "setup", "expected_behaviour", "pass_criteria"], ["scenario_id"],
                [(s.scenario_id, s.name, s.setup, s.expected_behaviour, s.pass_criteria) for s in ds.scenarios.values()])
        db.execute("INSERT INTO meta(key, value) VALUES ('seeded_from', 'workbook') ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value")
    return True


def seed_from_workbook(db: Database, path: str | Path, force: bool = False) -> bool:
    return seed_dataset(db, load_dataset(path), force)


def load_dataset_from_db(db: Database) -> Dataset:
    """Typed, read-only reference data straight from SQL (same Dataset the core already uses)."""
    if not is_seeded(db):
        raise DataError("database has no reference data; run scripts/init_db.py")
    retailers = {r["retailer_id"]: Retailer(r["retailer_id"], r["name"], r["city"], r["state"], r["language"], r["outlet_type"],
                                            r["segment"], r["distributor_id"], r["contact_id"], r["estimated_monthly_sales"])
                 for r in db.query("SELECT * FROM retailers ORDER BY retailer_id")}
    products = {p["sku"]: Product(p["sku"], p["brand"], p["name"], p["pack_size"], p["category"], p["mrp"], p["billing_price"],
                                  p["selling_unit"], p["moq"]) for p in db.query("SELECT * FROM products ORDER BY sku")}
    stock = {(s["distributor_id"], s["sku"]): StockRecord(s["distributor_id"], s["sku"], s["units"], s["reported_status"], s["last_updated"])
             for s in db.query("SELECT * FROM distributor_inventory ORDER BY distributor_id, sku")}
    history = [HistoryRow(h["transaction_id"], h["retailer_id"], h["sku"], h["order_date"], h["last_order_qty"], h["previous_order_qty"],
                          h["avg_monthly_qty"], h["days_since_last_order"])
               for h in db.query("SELECT * FROM purchase_history ORDER BY transaction_id")]
    preferences = {p["retailer_id"]: Preference(p["retailer_id"], p["window_start"], p["window_end"], p["language"],
                                                tuple(b for b in p["brands"].split(",") if b), p["frequency_days"],
                                                p["typical_order_value"], p["cross_sell"], p["do_not_call"])
                   for p in db.query("SELECT * FROM retailer_preferences ORDER BY retailer_id")}
    scenarios = {s["scenario_id"]: Scenario(s["scenario_id"], s["name"], s["setup"], s["expected_behaviour"], s["pass_criteria"])
                 for s in db.query("SELECT * FROM call_scenarios ORDER BY scenario_id")}
    if not stock:
        raise DataError("inventory table has no rows")
    return Dataset(retailers, products, preferences, history, stock, scenarios)


OPERATIONAL_TABLES = ("order_lines", "orders", "tasks", "call_turns", "events", "calls", "suppression")


def reset_operational(db: Database) -> dict[str, int]:
    """Delete everything the running system wrote (orders, tasks, calls, transcripts, events, DNC/suppression additions).
    Reference data (retailers, products, stock, history, preferences) is left alone. Returns rows deleted per table."""
    deleted = {}
    with db.transaction():
        for t in OPERATIONAL_TABLES:  # children before parents
            deleted[t] = db.execute(f"DELETE FROM {t}")  # noqa: S608 - fixed table names
    return deleted
