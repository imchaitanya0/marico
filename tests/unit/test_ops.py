"""Remaining architecture items: dropped-call callback, campaign call list, rep work queue, metrics, admin key."""
import json
from datetime import datetime

from fastapi.testclient import TestClient

from app.adapters.llm import ScriptedLLM
from app.api import create_app
from app.config import Settings
from app.main import build_stack


def say(t):
    return json.dumps({"say": t})


def tool(n, **a):
    return json.dumps({"tool": n, "args": a})


def stack_for(db, replies=(), key=None):
    st = build_stack(Settings(admin_api_key=key), db=db, llm=ScriptedLLM(list(replies)))
    return st, TestClient(create_app(st.service, st, st.admin_api_key))


# ---- dropped call -> callback, nothing committed -------------------------------------------
def test_drop_mid_order_creates_one_callback_and_no_order(db):
    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("propose_line", sku="P001", qty=5), say("aur kuch?")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.text_turn(cid, "5 chahiye")
    assert st.service.end_call(cid)["end_reason"] == "CALLER_HANGUP"
    st.service.end_call(cid)  # hanging up twice must not duplicate the task
    tasks = c.get("/api/tasks", params={"retailer_id": "R003"}).json()
    assert [t["type"] for t in tasks] == ["CALLBACK"] and "dropped mid-order" in tasks[0]["details"]
    assert c.get("/api/orders").json() == []


def test_hangup_with_empty_draft_creates_no_task(db):
    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.end_call(cid)
    assert c.get("/api/tasks").json() == []


# ---- campaign call list from real call history --------------------------------------------
def test_call_list_respects_window_dnc_and_contacted_today(db):
    st, c = stack_for(db)
    base = c.get("/api/campaign/call-list", params={"at": "2026-12-09T17:30:00", "limit": 500}).json()
    ids = [x["retailer_id"] for x in base["list"]]
    assert base["count"] == len(ids) == 39 and "R001" not in ids and "R003" not in ids  # DNC and outside window
    assert base["list"] == sorted(base["list"], key=lambda x: -x["score"])
    top = ids[0]
    # a call to the top retailer completed earlier today -> no longer callable
    st.calls.start_call("c-top", top, datetime(2026, 12, 9, 17, 0), "Hindi")
    st.calls({"call_id": "c-top", "retailer_id": top, "event_type": "call_ended", "ts": "2026-12-09T17:05:00", "outcome": "COMPLETED"})
    after = [x["retailer_id"] for x in c.get("/api/campaign/call-list", params={"at": "2026-12-09T17:30:00", "limit": 500}).json()["list"]]
    assert top not in after and len(after) == 38
    # a dropped call is retried only after the retry delay
    nxt = after[0]
    st.calls.start_call("c-drop", nxt, datetime(2026, 12, 9, 17, 20), "Hindi")
    st.calls({"call_id": "c-drop", "retailer_id": nxt, "event_type": "call_ended", "ts": "2026-12-09T17:21:00", "outcome": "NO_ANSWER"})
    soon = [x["retailer_id"] for x in c.get("/api/campaign/call-list", params={"at": "2026-12-09T17:30:00", "limit": 500}).json()["list"]]
    later = [x["retailer_id"] for x in c.get("/api/campaign/call-list", params={"at": "2026-12-09T18:30:00", "limit": 500}).json()["list"]]
    assert nxt not in soon and nxt in later


def test_attempts_mapping_skips_blocked_dnc(db):
    st, _ = stack_for(db)
    st.calls.start_call("a", "R001", datetime(2026, 12, 9, 10, 0), "Hindi")
    st.calls({"call_id": "a", "retailer_id": "R001", "event_type": "call_ended", "ts": "2026-12-09T10:00:00", "outcome": "BLOCKED_DNC"})
    st.calls.start_call("b", "R003", datetime(2026, 12, 9, 11, 0), "Hindi")
    st.calls({"call_id": "b", "retailer_id": "R003", "event_type": "call_ended", "ts": "2026-12-09T11:01:00", "outcome": "CALLER_HANGUP"})
    st.calls.start_call("open", "R004", datetime(2026, 12, 9, 12, 0), "Hindi")  # never closed
    got = {(a.retailer_id, a.outcome) for a in st.calls.attempts(datetime(2026, 12, 1))}
    assert got == {("R003", "DROPPED"), ("R004", "DROPPED")}


# ---- rep work queue ---------------------------------------------------------------------------
def test_task_lifecycle_over_the_api_persists(db):
    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("log_complaint", details="wrong qty"), say("sorry")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.text_turn(cid, "galat quantity aaya")
    tid = c.get("/api/tasks").json()[0]["id"]
    assert c.post(f"/api/tasks/{tid}/assign", json={"owner": "rep-7"}).json()["owner"] == "rep-7"
    assert c.post(f"/api/tasks/{tid}/start").json()["status"] == "IN_PROGRESS"
    assert c.post(f"/api/tasks/{tid}/start").status_code == 409                      # illegal transition
    done = c.post(f"/api/tasks/{tid}/complete", json={"outcome": "refund issued"}).json()
    assert done["status"] == "DONE" and done["outcome"] == "refund issued"
    assert db.one("SELECT status, owner, outcome FROM tasks WHERE task_id=?", (tid,)) == {"status": "DONE", "owner": "rep-7", "outcome": "refund issued"}
    assert c.get("/api/tasks", params={"owner": "rep-7", "status": "DONE"}).json()[0]["id"] == tid
    assert c.post("/api/tasks/T-99999/start").status_code == 404
    assert c.post(f"/api/tasks/{tid}/assign", json={}).status_code == 422
    assert c.post(f"/api/tasks/{tid}/complete", json={}).status_code == 422
    assert c.post(f"/api/tasks/{tid}/explode").status_code == 404


def test_task_cancel(db):
    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("create_callback", note="x"), say("ok")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.text_turn(cid, "baad mein")
    tid = c.get("/api/tasks").json()[0]["id"]
    assert c.post(f"/api/tasks/{tid}/cancel").json()["status"] == "CANCELLED"


# ---- admin key ---------------------------------------------------------------------------------
def test_admin_key_protects_write_endpoints_only(db):
    st, c = stack_for(db, key="s3cret")
    body = {"distributor_id": "D001", "sku": "P001", "units": 50}
    assert c.put("/api/inventory", json=body).status_code == 401
    assert c.put("/api/inventory", json=body, headers={"X-API-Key": "wrong"}).status_code == 401
    assert c.put("/api/inventory", json=body, headers={"X-API-Key": "s3cret"}).status_code == 200
    assert c.post("/api/tasks/T-00001/start").status_code == 401
    assert c.get("/api/inventory/D001").status_code == 200       # reads stay open
    assert c.get("/api/db/health").status_code == 200


def test_without_a_key_the_prototype_stays_open(db):
    _, c = stack_for(db)
    assert c.put("/api/inventory", json={"distributor_id": "D001", "sku": "P001", "units": 50}).status_code == 200


def test_settings_hides_admin_key():
    s = Settings(admin_api_key="topsecret")
    assert "topsecret" not in repr(s)


# ---- metrics -----------------------------------------------------------------------------------
def test_metrics_endpoint_summarises_stored_events(db):
    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    m = c.get("/api/metrics").json()
    assert m["calls"] == 1 and m["turns"] == 1 and m["latency"]["llm_call"]["n"] == 2 and m["order_conversion"] == 0.0


def test_reset_operational_clears_only_what_the_system_wrote(db):
    from app.db.seed import reset_operational

    st, c = stack_for(db, [tool("verify_identity", result="confirmed"), say("ok"), tool("mark_do_not_call"), say("sorry")])
    cid = st.service.start_call("R003")["call_id"]
    st.service.text_turn(cid, "haan")
    st.service.text_turn(cid, "dobara call mat karna")
    assert db.table_counts()["tasks"] == 1 and db.table_counts()["suppression"] == 1
    deleted = reset_operational(db)
    after = db.table_counts()
    assert deleted["tasks"] == 1 and deleted["calls"] == 1 and deleted["suppression"] == 1
    assert all(after[t] == 0 for t in ("orders", "order_lines", "tasks", "calls", "call_turns", "events", "suppression"))
    assert after["retailers"] == 100 and after["distributor_inventory"] == 200   # reference data untouched
