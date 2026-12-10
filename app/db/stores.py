"""PostgreSQL-backed implementations of the persistence seams in app/core: inventory, orders, tasks, suppression,
plus call records and the event log. Each one is a thin mapping between SQL rows and the existing dataclasses."""
from __future__ import annotations

import json
from datetime import date, datetime

from psycopg.types.json import Jsonb

from app.core.eligibility import Attempt
from app.core.inventory import InventoryError, StockCheck
from app.core.order import Order, OrderLine, OrderStatus
from app.core.tasks import Task, TaskStatus, TaskType
from app.db.database import Database


def _jsonb(obj) -> Jsonb:
    return Jsonb(obj, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))


# ---------------------------------------------------------------- inventory
class DbInventory:
    """Reads distributor stock from the database on every check, so a stock update is visible to the next call.
    Staleness is computed from the row's last_updated date; the source stays "snapshot" until a live feed writes here."""

    def __init__(self, db: Database, today: date | None = None, max_age_days: int = 2):
        self._db, self._today, self._max_age = db, today, max_age_days

    def _now(self) -> date:
        return self._today or date.today()

    def check(self, distributor_id: str, sku: str) -> StockCheck:
        row = self._db.one("SELECT units, last_updated FROM distributor_inventory WHERE distributor_id=? AND sku=?",
                           (distributor_id, sku))
        if row is None:
            raise InventoryError(f"no stock record for {distributor_id}/{sku}")
        as_of = row["last_updated"]
        return StockCheck(distributor_id, sku, row["units"], "snapshot", as_of, (self._now() - as_of).days > self._max_age, False)

    def set_stock(self, distributor_id: str, sku: str, units: int, as_of: date | None = None) -> None:
        """Admin/feed write. Keeps last_updated unless `as_of` is given."""
        if units < 0:
            raise InventoryError("stock cannot be negative")
        n = self._db.execute(
            "UPDATE distributor_inventory SET units=?, last_updated=COALESCE(?::date, last_updated), "
            "reported_status=CASE WHEN ? = 0 THEN 'Out of stock' WHEN ? <= 15 THEN 'Low stock' ELSE 'Available' END "
            "WHERE distributor_id=? AND sku=?",
            (units, as_of, units, units, distributor_id, sku))
        if n == 0:
            raise InventoryError(f"no stock record for {distributor_id}/{sku}")

    def list_for(self, distributor_id: str, sku: str | None = None) -> list[dict]:
        rows = self._db.query("SELECT i.sku, p.name, p.pack_size, i.units, i.reported_status, i.last_updated FROM distributor_inventory i "
                              "JOIN products p ON p.sku=i.sku WHERE i.distributor_id=?" + (" AND i.sku=?" if sku else "") + " ORDER BY i.sku",
                              (distributor_id, sku) if sku else (distributor_id,))
        return [{"sku": r["sku"], "name": f'{r["name"]} {r["pack_size"]}', "units": r["units"], "status": r["reported_status"],
                 "as_of": r["last_updated"].isoformat()} for r in rows]

    set = set_stock  # same call shape as the in-memory test inventories


# ---------------------------------------------------------------- orders
class DbOrderStore:
    def __init__(self, db: Database):
        self._db = db

    def upsert(self, o: Order) -> None:
        with self._db.transaction():
            self._db.execute(
                """INSERT INTO orders(order_id, call_id, retailer_id, distributor_id, status, version,
                       subject_to_distributor_confirmation, stock_as_of, idempotency_key, oms_ack_id, oms_reason, order_value, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,now())
                   ON CONFLICT(order_id) DO UPDATE SET status=excluded.status, version=excluded.version,
                       subject_to_distributor_confirmation=excluded.subject_to_distributor_confirmation,
                       stock_as_of=excluded.stock_as_of, idempotency_key=excluded.idempotency_key, oms_ack_id=excluded.oms_ack_id,
                       oms_reason=excluded.oms_reason, order_value=excluded.order_value, updated_at=now()""",
                (o.order_id, o.call_id, o.retailer_id, o.distributor_id, o.status.value, o.version,
                 o.subject_to_distributor_confirmation, o.stock_as_of, o.idempotency_key, o.oms_ack_id, o.oms_reason, o.total))
            self._db.execute("DELETE FROM order_lines WHERE order_id=?", (o.order_id,))
            self._db.executemany("INSERT INTO order_lines(order_id, pos, sku, qty, unit_price, line_value) VALUES (?,?,?,?,?,?)",
                                 [(o.order_id, i, l.sku, l.qty, l.unit_price, l.line_value) for i, l in enumerate(o.lines.values())])

    def _build(self, r) -> Order:
        lines = {l["sku"]: OrderLine(l["sku"], l["qty"], l["unit_price"], l["line_value"])
                 for l in self._db.query("SELECT * FROM order_lines WHERE order_id=? ORDER BY pos", (r["order_id"],))}
        return Order(r["order_id"], r["call_id"], r["retailer_id"], r["distributor_id"], lines, r["version"], OrderStatus(r["status"]),
                     r["subject_to_distributor_confirmation"], r["stock_as_of"], r["idempotency_key"], r["oms_ack_id"], r["oms_reason"])

    def load_all(self) -> list[Order]:
        return [self._build(r) for r in self._db.query("SELECT * FROM orders ORDER BY seq")]

    def get(self, order_id: str) -> Order | None:
        r = self._db.one("SELECT * FROM orders WHERE order_id=?", (order_id,))
        return self._build(r) if r else None

    def list(self, retailer_id: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
        sql, args = "SELECT order_id FROM orders WHERE 1=1", []
        if retailer_id:
            sql, args = sql + " AND retailer_id=?", args + [retailer_id]
        if status:
            sql, args = sql + " AND status=?", args + [status]
        rows = self._db.query(sql + " ORDER BY seq DESC LIMIT ?", [*args, limit])
        return [self.get(r["order_id"]).to_dict() for r in rows]


# ---------------------------------------------------------------- tasks
class DbTaskRepo:
    def __init__(self, db: Database):
        self._db = db

    def save(self, t: Task) -> None:
        self._db.execute(
            """INSERT INTO tasks(task_id, type, retailer_id, call_id, priority, reason, details, due_at, owner_queue, created_at,
                   status, owner, outcome, history) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(task_id) DO UPDATE SET status=excluded.status, owner=excluded.owner, outcome=excluded.outcome,
                   history=excluded.history, due_at=excluded.due_at, details=excluded.details""",
            (t.task_id, t.type.value, t.retailer_id, t.call_id, t.priority, t.reason, t.details,
             t.due_at, t.owner_queue, t.created_at, t.status.value, t.owner, t.outcome,
             _jsonb([[s.value, ts.isoformat()] for s, ts in t.history])))

    @staticmethod
    def _build(r) -> Task:
        hist = [(TaskStatus(s), datetime.fromisoformat(ts)) for s, ts in r["history"]]
        return Task(r["task_id"], TaskType(r["type"]), r["retailer_id"], r["call_id"], r["priority"], r["reason"], r["details"],
                    r["due_at"], r["owner_queue"], r["created_at"], TaskStatus(r["status"]), r["owner"],
                    r["outcome"], hist)

    def load_all(self) -> list[Task]:
        return [self._build(r) for r in self._db.query("SELECT * FROM tasks ORDER BY task_id")]

    def list(self, queue: str | None = None, status: str | None = None, retailer_id: str | None = None, limit: int = 100,
             task_id: str | None = None, owner: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM tasks WHERE 1=1", []
        for col, val in (("owner_queue", queue), ("status", status), ("retailer_id", retailer_id), ("task_id", task_id), ("owner", owner)):
            if val:
                sql, args = sql + f" AND {col}=?", args + [val]
        out = []
        for r in self._db.query(sql + " ORDER BY task_id DESC LIMIT ?", [*args, limit]):
            t = self._build(r)
            out.append({"id": t.task_id, "type": t.type.value, "retailer_id": t.retailer_id, "call_id": t.call_id, "priority": t.priority,
                        "reason": t.reason, "details": t.details, "due_at": t.due_at.isoformat() if t.due_at else None,
                        "queue": t.owner_queue, "status": t.status.value, "owner": t.owner, "outcome": t.outcome})
        return out


# ---------------------------------------------------------------- suppression
class DbSuppressionRepo:
    def __init__(self, db: Database):
        self._db = db

    def load(self) -> tuple[set[str], dict[str, datetime]]:
        rows = self._db.query("SELECT * FROM suppression")
        return ({r["retailer_id"] for r in rows if r["dnc"]},
                {r["retailer_id"]: r["suppressed_until"] for r in rows if r["suppressed_until"]})

    def save_dnc(self, retailer_id: str) -> None:
        self._db.execute("INSERT INTO suppression(retailer_id, dnc) VALUES (?, TRUE) ON CONFLICT(retailer_id) DO UPDATE SET dnc=TRUE", (retailer_id,))

    def save_until(self, retailer_id: str, until: datetime) -> None:
        self._db.execute("INSERT INTO suppression(retailer_id, dnc, suppressed_until) VALUES (?, FALSE, ?) "
                         "ON CONFLICT(retailer_id) DO UPDATE SET suppressed_until=excluded.suppressed_until", (retailer_id, until))


# ---------------------------------------------------------------- calls and events
class CallStore:
    """Call records, transcript turns and the structured event log. `record_event` is usable as an event sink."""

    def __init__(self, db: Database):
        self._db = db

    def start_call(self, call_id: str, retailer_id: str, started_at: datetime, language: str | None) -> None:
        self._db.execute("INSERT INTO calls(call_id, retailer_id, started_at, language) VALUES (?,?,?,?) ON CONFLICT (call_id) DO NOTHING",
                         (call_id, retailer_id, started_at, language))

    def end_call(self, call_id: str, ended_at: datetime, reason: str | None) -> None:
        self._db.execute("UPDATE calls SET ended_at=?, end_reason=? WHERE call_id=?", (ended_at, reason, call_id))

    def add_turn(self, call_id: str, role: str, text: str, confidence: float | None = None) -> None:
        if self._db.one("SELECT 1 FROM calls WHERE call_id=?", (call_id,)):
            self._db.execute("INSERT INTO call_turns(call_id, role, text, confidence) VALUES (?,?,?,?)", (call_id, role, text, confidence))

    def record_event(self, ev: dict) -> None:
        self._db.execute("INSERT INTO events(call_id, retailer_id, event_type, ts, latency_ms, payload) VALUES (?,?,?,?::timestamp,?,?)",
                         (ev["call_id"], ev.get("retailer_id"), ev["event_type"], str(ev["ts"]), ev.get("latency_ms"), _jsonb(ev)))
        if ev["event_type"] == "call_ended":
            self._db.execute("UPDATE calls SET ended_at=?::timestamp, end_reason=? WHERE call_id=?", (str(ev["ts"]), ev.get("outcome"), ev["call_id"]))

    __call__ = record_event

    def events(self, call_id: str | None = None) -> list[dict]:
        rows = self._db.query("SELECT payload FROM events" + (" WHERE call_id=?" if call_id else "") + " ORDER BY id",
                              (call_id,) if call_id else ())
        return [r["payload"] for r in rows]

    def list_calls(self, retailer_id: str | None = None, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM calls" + (" WHERE retailer_id=?" if retailer_id else "") + " ORDER BY seq DESC LIMIT ?"
        rows = self._db.query(sql, ([retailer_id] if retailer_id else []) + [limit])
        return [{k: v for k, v in r.items() if k != "seq"} for r in rows]

    # call end reasons -> contact-policy outcomes (architecture 13.8)
    _OUTCOME = {"CALLER_HANGUP": "DROPPED", "BLOCKED_DNC": None}

    def attempts(self, since: datetime) -> list[Attempt]:
        """Dial attempts since `since`, derived from the calls table, for the contact-frequency and retry rules."""
        out = []
        for r in self._db.query("SELECT retailer_id, started_at, end_reason FROM calls WHERE started_at >= ? ORDER BY started_at", (since,)):
            reason = r["end_reason"] or "DROPPED"  # still open or never closed: treat as a dropped attempt
            outcome = self._OUTCOME.get(reason, reason)
            if outcome:
                out.append(Attempt(r["retailer_id"], r["started_at"], outcome))
        return out

    def transcript(self, call_id: str) -> list[dict]:
        return [dict(r) for r in self._db.query("SELECT role, text, confidence FROM call_turns WHERE call_id=? ORDER BY id", (call_id,))]
