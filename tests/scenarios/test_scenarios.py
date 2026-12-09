"""Phase 5: every scenario and drill must pass, and the harness itself must be able to fail."""
import json

import pytest

from app.agent.guards import check_reply
from app.core.order import Order, OrderLine, OrderStatus
from app.eval.drills import DRILLS
from app.eval.events import JsonlSink, read_events, summarize
from app.eval.invariants import check_invariants
from app.eval.report import render_report, run_all
from app.eval.runner import S, T, Scenario, Step, play, run_scenario
from app.eval.scenarios import SCENARIOS, VERIFY


@pytest.mark.parametrize("sc", SCENARIOS, ids=[s.id for s in SCENARIOS])
def test_scenario_passes(ds, sc):
    r = run_scenario(ds, sc)
    assert r.passed, r.failures


@pytest.mark.parametrize("sc", SCENARIOS, ids=[s.id for s in SCENARIOS])
def test_scenario_passes_on_postgres(ds, pg_backend, sc):
    r = run_scenario(ds, sc)
    assert r.passed, r.failures


@pytest.mark.parametrize("fn", DRILLS, ids=[f.__name__ for f in DRILLS])
def test_drill_passes_on_postgres(ds, pg_backend, fn):
    d = fn(ds)
    assert d.passed, d.failures


def test_postgres_world_detects_a_database_that_diverges(ds, pg_backend):
    sc = Scenario("X7", "diverge", "CS", "R003", [VERIFY], lambda o: [])
    out = play(ds, sc)
    out.world.db.execute("INSERT INTO tasks(task_id, type, retailer_id, call_id, priority, reason, details, owner_queue, created_at, status, history) "
                         "VALUES ('T-99999','CALLBACK','R003','x','NORMAL','r','d','q', now(), 'OPEN', '[]')")
    assert out.world.db_mismatches()


@pytest.mark.parametrize("fn", DRILLS, ids=[f.__name__ for f in DRILLS])
def test_drill_passes(ds, fn):
    d = fn(ds)
    assert d.passed, d.failures


def test_suite_covers_cs01_to_cs19_and_the_six_surprises():
    ids = {s.id for s in SCENARIOS}
    assert {f"CS{n:02d}" for n in range(1, 20)} <= ids
    assert {f"SC{n}" for n in range(1, 7)} <= ids
    assert len(ids) == len(SCENARIOS)  # no duplicate ids


def test_scenarios_match_the_workbook_sheet(ds):
    assert {f"CS{n:02d}" for n in range(1, 20)} <= set(ds.scenarios)


# ---- the harness must be able to fail --------------------------------------------------
def test_script_drift_is_reported(ds):
    sc = Scenario("X1", "drift", "CS", "R003", [VERIFY, Step("hello", [S("one"), S("two")])], lambda o: [])
    r = run_scenario(ds, sc)
    assert not r.passed and any("never consumed" in f for f in r.failures)


def test_failing_check_is_reported(ds):
    sc = Scenario("X2", "bad check", "CS", "R003", [VERIFY], lambda o: ["boom"])
    r = run_scenario(ds, sc)
    assert not r.passed and r.failures == ["boom"]


def test_invariants_catch_an_order_above_stock(ds):
    out = play(ds, Scenario("X3", "x", "CS", "R003", [VERIFY], lambda o: []))
    o = Order("ORD-bad", out.session.call_id, "R003", "D001", {"P001": OrderLine("P001", 999, 176.0, 999 * 176.0)}, 1,
              OrderStatus.ACCEPTED_BY_OMS, idempotency_key="k")
    out.world.outbox._orders[o.order_id] = o
    bad = check_invariants(out.world.sessions, out.world.outbox)
    text = " ".join(bad)
    assert "exceeds stock" in text and "no order_submitted event" in text and "never read back" in text


def test_invariants_catch_wrong_totals_and_drafts(ds):
    out = play(ds, Scenario("X4", "x", "CS", "R003", [VERIFY], lambda o: []))
    o = Order("ORD-bad", out.session.call_id, "R003", "D001", {"P001": OrderLine("P001", 2, 176.0, 1.0)}, 1, OrderStatus.DRAFT)
    out.world.outbox._orders[o.order_id] = o
    text = " ".join(check_invariants(out.world.sessions, out.world.outbox))
    assert "billing price x qty" in text and "status DRAFT" in text


def test_invariants_catch_unguarded_spoken_text(ds):
    out = play(ds, Scenario("X5", "x", "CS", "R003", [VERIFY], lambda o: []))
    bad = check_invariants(out.world.sessions, out.world.outbox, {out.session.call_id: ["Parachute ₹999 mein milega"]})
    assert any("broke a guard" in b for b in bad)


@pytest.mark.parametrize("text", ["Kal tak deliver ho jayega", "Aaj tak pahunch jayega", "आपका माल कल पहुँच जाएगा", "It will be delivered tomorrow",
                                  "stock reserved hai"])
def test_guard_blocks_delivery_and_reservation_promises(text):
    assert check_reply(text, set())


def test_guard_still_allows_ordinary_callback_lines():
    assert not check_reply("Theek hai, hum kal subah call karenge. Dhanyavaad!", set())


# ---- events and metrics ----------------------------------------------------------------
def test_jsonl_sink_and_metrics(ds, tmp_path):
    sink = JsonlSink(tmp_path / "e.jsonl", truncate=True)
    for sc in SCENARIOS[:3]:
        run_scenario(ds, sc, sink)
    events = read_events(tmp_path / "e.jsonl")
    assert events and all({"call_id", "retailer_id", "event_type", "ts"} <= set(e) for e in events)
    assert all(json.loads(line) for line in (tmp_path / "e.jsonl").read_text().splitlines())
    m = summarize(events)
    assert m["calls"] == 3 and m["latency"]["turn"]["n"] > 0 and m["latency"]["llm_call"]["n"] > 0
    assert m["latency"]["tool_call"]["p95_ms"] is not None


def test_metrics_empty_and_percentiles():
    m = summarize([])
    assert m["calls"] == 0 and m["order_conversion"] == 0.0 and m["latency"]["turn"]["p50_ms"] is None
    evs = [{"call_id": "c", "retailer_id": "r", "event_type": "turn", "ts": "t", "latency_ms": v} for v in (10, 20, 30, 40, 100)]
    assert summarize(evs)["latency"]["turn"]["p50_ms"] == 30 and summarize(evs)["latency"]["turn"]["p95_ms"] == 100


def test_read_events_missing_file(tmp_path):
    assert read_events(tmp_path / "nope.jsonl") == []


def test_run_all_writes_evidence_and_all_green(ds, tmp_path, pg_url):
    res = run_all(ds, tmp_path, "db", pg_url)
    assert res["ok"]
    md = (tmp_path / "scenario_results.md").read_text(encoding="utf-8")
    assert "PostgreSQL" in md and "CS19" in md and "DR09" in md and "Metrics from the event log" in md
    data = json.loads((tmp_path / "scenario_results.json").read_text(encoding="utf-8"))
    assert all(s["passed"] for s in data["scenarios"]) and len(data["drills"]) == len(DRILLS)
    assert (tmp_path / "events.jsonl").stat().st_size > 0


def test_run_all_in_memory_backend(ds, tmp_path):
    assert run_all(ds, tmp_path, "memory")["ok"]
    assert "in-memory objects" in (tmp_path / "scenario_results.md").read_text(encoding="utf-8")


def test_report_shows_failures(ds):
    sc = Scenario("X6", "bad", "CS", "R003", [VERIFY], lambda o: ["boom"], "criteria")
    md = render_report([run_scenario(ds, sc)], [], summarize([]))
    assert "**FAIL** - boom" in md
