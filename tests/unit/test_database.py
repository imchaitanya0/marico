"""Phase 5b: PostgreSQL replaces the workbook as the system of record."""
import json
from datetime import date, datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.adapters.llm import ScriptedLLM
from app.agent.session import CallSession
from app.api import create_app
from app.config import Settings
from app.core.data import DataError, load_dataset
from app.core.eligibility import SuppressionList
from app.core.inventory import InventoryError
from app.core.oms import MockOMS, Outbox
from app.core.order import Order, OrderLine, OrderStatus
from app.core.tasks import TaskStore, TaskType
from app.db.database import Database
from app.db.seed import is_seeded, load_dataset_from_db, seed_dataset, seed_from_workbook
from app.db.stores import CallStore, DbInventory, DbOrderStore, DbSuppressionRepo, DbTaskRepo
from app.main import build_stack
from app.voice.service import CallService

NOW = datetime(2026, 12, 9, 15, 30)


def reopen(d: Database) -> Database:
    """Simulate a process restart: close the connection and open a new one on the same schema."""
    d.close()
    return Database(d.url, d.schema)


# ---- schema and seed -------------------------------------------------------------------
def test_seed_is_idempotent_and_counts_match(db, workbook_path):
    assert is_seeded(db)
    assert seed_from_workbook(db, workbook_path) is False
    c = db.table_counts()
    assert (c["retailers"], c["products"], c["distributor_inventory"], c["purchase_history"], c["retailer_preferences"],
            c["call_scenarios"]) == (100, 20, 200, 1000, 100, 19)


def test_dataset_from_db_equals_dataset_from_workbook(db, ds):
    d = load_dataset_from_db(db)
    assert (d.retailers, d.products, d.stock, d.history, d.preferences, d.scenarios) == \
           (ds.retailers, ds.products, ds.stock, ds.history, ds.preferences, ds.scenarios)
    assert d.snapshot_date == ds.snapshot_date and d.dnc_retailer_ids == ds.dnc_retailer_ids


def test_empty_database_is_refused(empty_db):
    with pytest.raises(DataError):
        load_dataset_from_db(empty_db)


def test_force_reseed_keeps_operational_data(db, ds):
    DbOrderStore(db).upsert(Order("O1", "c1", "R003", "D001", {"P001": OrderLine("P001", 2, 176.0, 352.0)}, 1))
    db.execute("UPDATE distributor_inventory SET units=1 WHERE distributor_id='D001' AND sku='P001'")
    assert seed_dataset(db, ds, force=True)
    assert db.one("SELECT units FROM distributor_inventory WHERE distributor_id='D001' AND sku='P001'")["units"] == 134
    assert DbOrderStore(db).get("O1") is not None


def test_constraints_reject_bad_rows(db):
    with pytest.raises(psycopg.errors.IntegrityError):
        db.execute("UPDATE distributor_inventory SET units=-1 WHERE sku='P001'")
    with pytest.raises(psycopg.errors.IntegrityError):
        db.execute("INSERT INTO orders(order_id, call_id, retailer_id, distributor_id, status, version, order_value) "
                   "VALUES ('O9','c','NOPE','D001','DRAFT',1,0)")  # unknown retailer
    with pytest.raises(psycopg.errors.IntegrityError):
        db.execute("INSERT INTO purchase_history VALUES ('TX','R003','NOSKU','2026-01-01',1,1,1,1)")


def test_transaction_rolls_back(db):
    before = db.one("SELECT mrp FROM products WHERE sku='P020'")["mrp"]
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.execute("UPDATE products SET mrp = mrp + 1 WHERE sku='P020'")
            raise RuntimeError("boom")
    assert db.one("SELECT mrp FROM products WHERE sku='P020'")["mrp"] == before
    with db.transaction():
        db.execute("UPDATE products SET mrp = mrp + 1 WHERE sku='P020'")
    assert db.one("SELECT mrp FROM products WHERE sku='P020'")["mrp"] == before + 1


def test_runs_on_real_postgres_with_native_types(db):
    assert db.server_version().split(".")[0].isdigit()
    r = db.one("SELECT mrp, last_updated FROM products p JOIN distributor_inventory i USING (sku) WHERE sku='P001' LIMIT 1")
    assert isinstance(r["mrp"], float) and isinstance(r["last_updated"], date)
    cols = {c["column_name"]: c["data_type"] for c in db.query(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = ? AND table_name IN ('orders','tasks','retailer_preferences')",
        (db.schema,))}
    assert cols["order_value"] == "numeric" and cols["history"] == "jsonb" and cols["do_not_call"] == "boolean"
    assert cols["window_start"] == "time without time zone" and cols["due_at"] == "timestamp without time zone"


def test_data_persists_across_reopen(db):
    d2 = reopen(db)
    assert is_seeded(d2) and d2.table_counts()["retailers"] == 100


# ---- inventory -------------------------------------------------------------------------
def test_db_inventory_reads_and_flags_stale(db):
    inv = DbInventory(db, date(2026, 12, 9))
    c = inv.check("D001", "P001")
    assert (c.units, c.source, c.as_of, c.stale, c.reserved) == (134, "snapshot", date(2026, 11, 20), True, False)
    assert DbInventory(db, date(2026, 11, 21)).check("D001", "P001").stale is False
    with pytest.raises(InventoryError):
        inv.check("D001", "NOPE")


def test_stock_update_is_seen_by_the_next_check_and_validates(db):
    inv = DbInventory(db, date(2026, 12, 9))
    inv.set_stock("D001", "P001", 7, date(2026, 12, 9))
    c = inv.check("D001", "P001")
    assert c.units == 7 and c.stale is False
    inv.set("D001", "P001", 3)  # keeps last_updated
    assert inv.check("D001", "P001").as_of == date(2026, 12, 9)
    with pytest.raises(InventoryError):
        inv.set_stock("D001", "P001", -1)
    with pytest.raises(InventoryError):
        inv.set_stock("D001", "NOPE", 1)
    assert inv.list_for("D001", "P001")[0]["units"] == 3 and inv.list_for("D001", "P001")[0]["status"] == "Low stock"
    inv.set_stock("D001", "P001", 0)
    assert inv.list_for("D001", "P001")[0]["status"] == "Out of stock"


# ---- orders ----------------------------------------------------------------------------
def _confirmed(i="1"):
    o = Order(f"ORD-{i}", f"call-{i}", "R003", "D001", {"P001": OrderLine("P001", 10, 176.0, 1760.0)}, 1, OrderStatus.CONFIRMED,
              True, date(2026, 11, 20), f"call-{i}:ORD-{i}:v1")
    return o


def test_outbox_persists_to_sql_and_survives_restart(db):
    d = db
    oms = MockOMS()
    oms.fail_next("timeout_before_accept", 3)
    ob = Outbox(oms, store=DbOrderStore(d))
    o = ob.submit(_confirmed())
    assert o.status is OrderStatus.PENDING_SYNC
    # "restart": a new process connects to the same database
    d2 = reopen(d)
    ob2 = Outbox(oms, store=DbOrderStore(d2))
    assert [x.status for x in ob2.all()] == [OrderStatus.PENDING_SYNC]
    done = ob2.retry_pending()
    assert done[0].status is OrderStatus.ACCEPTED_BY_OMS and len(oms.received) == 1
    again = DbOrderStore(d2).get("ORD-1")
    assert again.status is OrderStatus.ACCEPTED_BY_OMS and again.oms_ack_id and again.lines["P001"].qty == 10
    assert again.stock_as_of == date(2026, 11, 20) and again.subject_to_distributor_confirmation is True


def test_order_store_list_filters_and_unique_idempotency_key(db):
    s = DbOrderStore(db)
    s.upsert(_confirmed("1"))
    s.upsert(_confirmed("2"))
    assert len(s.list()) == 2 and len(s.list(status="CONFIRMED")) == 2 and s.list(retailer_id="R999") == []
    dup = _confirmed("3")
    dup.idempotency_key = "call-1:ORD-1:v1"
    with pytest.raises(psycopg.errors.IntegrityError):
        s.upsert(dup)


def test_order_lines_replaced_on_update(db):
    s = DbOrderStore(db)
    o = _confirmed()
    s.upsert(o)
    o.lines = {"P002": OrderLine("P002", 4, 84.0, 336.0)}
    s.upsert(o)
    assert list(s.get("ORD-1").lines) == ["P002"] and s.get("ORD-1").total == 336.0


# ---- tasks and suppression -------------------------------------------------------------
def test_tasks_persist_and_ids_continue(db):
    d = db
    ds = load_dataset_from_db(d)
    ts = TaskStore(ds, SuppressionList(DbSuppressionRepo(d)), DbTaskRepo(d))
    a = ts.create_complaint("R003", "c1", NOW, "wrong qty")
    ts.assign(a.task_id, "agent-7")
    ts.start(a.task_id)
    ts.complete(a.task_id, "resolved")
    ts.create_callback("R003", "c1", NOW, None, "after 5")
    d2 = reopen(d)
    ts2 = TaskStore(ds, SuppressionList(DbSuppressionRepo(d2)), DbTaskRepo(d2))
    tasks = {t.task_id: t for t in ts2.all()}
    assert tasks[a.task_id].status.value == "DONE" and tasks[a.task_id].owner == "agent-7" and tasks[a.task_id].outcome == "resolved"
    assert [h[0].value for h in tasks[a.task_id].history] == ["OPEN", "ASSIGNED", "IN_PROGRESS", "DONE"]
    nxt = ts2.log_insight("R003", "c2", NOW, "x")
    assert nxt.task_id == "T-00003"
    assert len(DbTaskRepo(d2).list(status="OPEN")) == 2 and DbTaskRepo(d2).list(queue="Delhi|Hindi")


def test_dnc_persists_and_blocks_after_restart(db):
    d = db
    ds = load_dataset_from_db(d)
    sup = SuppressionList(DbSuppressionRepo(d))
    TaskStore(ds, sup, DbTaskRepo(d)).mark_dnc("R003", "c1", NOW)
    sup.suppress_until("R004", datetime(2026, 12, 20, 10, 30))
    d2 = reopen(d)
    sup2 = SuppressionList(DbSuppressionRepo(d2))
    assert sup2.is_dnc("R003") and sup2.suppressed_until("R004") == datetime(2026, 12, 20, 10, 30)
    s = CallSession(ds, DbInventory(d2), Outbox(MockOMS()), TaskStore(ds, sup2), sup2, "R003", "c9", NOW)
    assert s.end_reason == "BLOCKED_DNC"


# ---- calls, events ---------------------------------------------------------------------
def test_call_store_records_turns_events_and_end(db):
    cs = CallStore(db)
    cs.start_call("c1", "R003", NOW, "Hindi")
    cs.add_turn("c1", "agent", "namaste")
    cs.add_turn("c1", "retailer", "haan", 0.9)
    cs.add_turn("ghost", "agent", "ignored")  # no such call: skipped, not an error
    cs({"call_id": "c1", "retailer_id": "R003", "event_type": "turn", "ts": NOW.isoformat(), "latency_ms": 12.5})
    cs({"call_id": "c1", "retailer_id": "R003", "event_type": "call_ended", "ts": NOW.isoformat(), "outcome": "COMPLETED"})
    assert [t["text"] for t in cs.transcript("c1")] == ["namaste", "haan"]
    assert [e["event_type"] for e in cs.events("c1")] == ["turn", "call_ended"] and len(cs.events()) == 2
    c = cs.list_calls("R003")[0]
    assert c["end_reason"] == "COMPLETED" and c["ended_at"]
    assert db.one("SELECT latency_ms FROM events WHERE event_type='turn'")["latency_ms"] == 12.5


# ---- the full stack on SQL -------------------------------------------------------------
def _stack(db, replies):
    return build_stack(Settings(), db=db, llm=ScriptedLLM(replies))


def say(t):
    return json.dumps({"say": t})


def tool(n, **a):
    return json.dumps({"tool": n, "args": a})


def test_end_to_end_call_is_stored_in_sql(db):
    st = _stack(db, [tool("verify_identity", result="confirmed"), say("Aaj kya chahiye?"),
                     tool("propose_line", sku="P001", qty=10), tool("get_order_summary"), say("Parachute 500 ml 10 piece, kul ₹1760. Confirm?"),
                     tool("confirm_order", version=1, explicit_yes=True), tool("end_call"), say("Order capture ho gaya.")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan main hi hoon")
    st.service.text_turn(cid, "Parachute 500 ml 10")
    r = st.service.text_turn(cid, "haan")
    assert r["ended"]
    order = st.orders.list()[0]
    assert order["order_value"] == 1760.0 and order["status"] == "ACCEPTED_BY_OMS" and order["lines"][0]["sku"] == "P001"
    assert [t["role"] for t in st.calls.transcript(cid)][:2] == ["agent", "retailer"]
    call = st.calls.list_calls()[0]
    assert call["call_id"] == cid and call["end_reason"] == "COMPLETED"
    types = {e["event_type"] for e in st.calls.events(cid)}
    assert {"agent_opening", "llm_call", "tool_call", "order_submitted", "turn", "call_ended"} <= types


def test_stock_change_in_db_changes_what_the_agent_can_order(db):
    st = _stack(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("propose_line", sku="P001", qty=50), say("kam stock hai")])
    st.inventory.set_stock("D001", "P001", 5)
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.text_turn(cid, "50 chahiye")
    errs = [e["error"] for e in st.calls.events(cid) if e["event_type"] == "tool_call" and e.get("error")]
    assert errs == ["EXCEEDS_STOCK"] and st.orders.list() == []


def test_dnc_retailer_call_is_recorded_as_blocked(db):
    st = _stack(db, [])
    r = st.service.start_call("R001")
    assert r["ended"] and st.calls.list_calls()[0]["end_reason"] == "BLOCKED_DNC"


def test_http_api_reads_the_database(db):
    st = _stack(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("create_callback", note="later"), tool("end_call"), say("bye")])
    c = TestClient(create_app(st.service, st))
    h = c.get("/api/db/health").json()
    assert h["tables"]["retailers"] == 100 and h["engine"] == "postgresql" and h["version"].split(".")[0].isdigit()
    cid = c.post("/api/calls", json={"retailer_id": "R003"}).json()["call_id"]
    c.post(f"/api/calls/{cid}/text", json={"text": "haan"})
    assert c.post(f"/api/calls/{cid}/text", json={"text": "baad mein"}).json()["ended"]
    tasks = c.get("/api/tasks", params={"status": "OPEN"}).json()
    assert tasks[0]["type"] == "CALLBACK" and tasks[0]["call_id"] == cid
    hist = c.get("/api/history/calls").json()
    assert hist[0]["call_id"] == cid
    detail = c.get(f"/api/history/calls/{cid}").json()
    assert detail["transcript"] and detail["events"]
    assert c.get("/api/history/calls/nope").status_code == 404
    assert c.get("/api/orders").json() == [] and c.get("/api/orders/nope").status_code == 404
    inv = c.get("/api/inventory/D001", params={"sku": "P001"}).json()
    assert inv[0]["units"] == 134
    put = c.put("/api/inventory", json={"distributor_id": "D001", "sku": "P001", "units": 40}).json()
    assert put["units"] == 40 and put["as_of"] == date.today().isoformat()
    assert c.put("/api/inventory", json={"distributor_id": "D001", "sku": "P001", "units": -2}).status_code == 400
    assert c.get("/api/inventory/NOPE").status_code == 404
    assert db.one("SELECT units FROM distributor_inventory WHERE distributor_id='D001' AND sku='P001'")["units"] == 40


def test_open_database_seeds_an_empty_database(pg_url):
    from app.main import open_database

    d = open_database(pg_url, schema="t_open_database_test")
    try:
        assert is_seeded(d)
        assert len(load_dataset_from_db(d).retailers) == 100
    finally:
        d.drop()


def test_concurrent_calls_do_not_corrupt_state(db):
    """FastAPI serves sync endpoints on a thread pool: many calls at once must each get their own order and transcript."""
    from concurrent.futures import ThreadPoolExecutor

    def one(i):
        st = build_stack(Settings(), db=db, llm=ScriptedLLM([
            tool("verify_identity", result="confirmed"), say("ok"), tool("propose_line", sku="P001", qty=i + 1), tool("get_order_summary"),
            say("Confirm?"), tool("confirm_order", version=1, explicit_yes=True), tool("end_call"), say("done")]))
        cid = st.service.start_call("R003")["call_id"]
        for text in ("haan", f"{i + 1} chahiye", "haan"):
            st.service.text_turn(cid, text)
        return cid

    with ThreadPoolExecutor(8) as pool:
        cids = list(pool.map(one, range(8)))
    orders = DbOrderStore(db).list(limit=50)
    assert len(orders) == 8 and len({o["order_id"] for o in orders}) == 8
    assert sorted(o["lines"][0]["qty"] for o in orders) == list(range(1, 9))
    assert len(CallStore(db).list_calls(limit=50)) == 8 and set(cids) == {c["call_id"] for c in CallStore(db).list_calls(limit=50)}
