"""Run everything and write the evidence: D8 pass/fail table, drill table, JSONL events, metrics."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

from app.config import Settings
from app.core.data import Dataset, load_dataset
from app.eval.drills import DrillResult, run_drills
from app.eval.events import JsonlSink, read_events, render_metrics, summarize
from app.eval.runner import Result, TempDatabases, run_scenario, use_db_backend
from app.eval.scenarios import SCENARIOS

GROUPS = {"CS": "Challenge scenarios CS01-CS19", "SURPRISE": "Surprise scenarios", "ADVERSARIAL": "Adversarial model / retailer behaviour",
          "NOISY": "Noisy speech"}


def run_all(ds: Dataset, out_dir: str | Path, backend: str = "db", database_url: str | None = None) -> dict:
    """backend "db": every scenario/drill gets a fresh PostgreSQL schema (the production storage path), dropped afterwards.
    backend "memory": in-memory objects, no database needed."""
    temps = None
    if backend == "db":
        from app.db.devserver import resolve_url
        temps = TempDatabases(resolve_url(database_url, Path(__file__).resolve().parent.parent.parent / ".pgdata"))
        use_db_backend(temps)
    try:
        return _run_all(ds, out_dir, backend)
    finally:
        use_db_backend(None)
        if temps:
            temps.cleanup()


def _run_all(ds: Dataset, out_dir: str | Path, backend: str) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sink = JsonlSink(out / "events.jsonl", truncate=True)
    results = [run_scenario(ds, sc, sink) for sc in SCENARIOS]
    drills = run_drills(ds, sink)
    events = read_events(out / "events.jsonl")
    metrics = summarize(events, [o for r in results for o in r.order_objs])
    (out / "scenario_results.md").write_text(render_report(results, drills, metrics, backend), encoding="utf-8")
    (out / "scenario_results.json").write_text(json.dumps({
        "scenarios": [{"id": r.id, "name": r.name, "group": r.group, "passed": r.passed, "failures": r.failures} for r in results],
        "drills": [{"id": d.id, "name": d.name, "passed": d.passed, "observed": d.observed, "failures": d.failures} for d in drills],
        "backend": backend, "metrics": metrics}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"results": results, "drills": drills, "metrics": metrics,
            "ok": all(r.passed for r in results) and all(d.passed for d in drills)}


def _mark(ok: bool) -> str:
    return "PASS" if ok else "**FAIL**"


def render_report(results: list[Result], drills: list[DrillResult], metrics: dict, backend: str = "db") -> str:
    n_ok, n_drill_ok = sum(r.passed for r in results), sum(d.passed for d in drills)
    by = Counter(r.group for r in results)
    lines = [f"# Scenario evidence (D8)", "",
             f"Generated {date.today().isoformat()} by `scripts/run_scenarios.py`. Synthetic data only. "
             f"Storage backend: **{'PostgreSQL (a fresh schema per scenario, same tables as production)' if backend == 'db' else 'in-memory objects'}**.", "",
             f"**Scenarios: {n_ok}/{len(results)} pass. Drills: {n_drill_ok}/{len(drills)} pass.**", "",
             "How to read this: each scenario drives the real agent engine, tool layer, guards, order state machine, OMS outbox and "
             "task store with a **scripted** model. It proves the deterministic safety net (stock caps, identity gate, read-back plus "
             "explicit-yes gate, unit clarification, DNC, reply guards) and the business flow. It does not measure live-LLM "
             "conversation quality; that needs the live demo.", "",
             "Invariants checked after every scenario and drill: no order above stock; no order without a verified identity, a "
             "read-back of its final version, an explicit yes and a confirmation key; line value = billing price x qty; no DNC "
             "retailer dialled or ordered for; no draft survives a call; no spoken price, discount, reservation or delivery "
             "promise that a tool did not support.", ""]
    for g, title in GROUPS.items():
        rows = [r for r in results if r.group == g]
        if not rows:
            continue
        lines += [f"## {title} ({sum(r.passed for r in rows)}/{len(rows)})", "", "| ID | Scenario | Pass criteria | Orders | Tasks | Result |", "|---|---|---|---|---|---|"]
        for r in rows:
            detail = "" if r.passed else " - " + "; ".join(r.failures)
            lines.append(f"| {r.id} | {r.name} | {r.criteria} | {r.orders} | {r.tasks} | {_mark(r.passed)}{detail} |")
        lines.append("")
    lines += [f"## Failure drills ({n_drill_ok}/{len(drills)})", "", "| ID | Failure injected | Intended behaviour | Observed | Result |", "|---|---|---|---|---|"]
    for d in drills:
        detail = "" if d.passed else " - " + "; ".join(d.failures)
        lines.append(f"| {d.id} | {d.name}: {d.trigger} | {d.expected} | {d.observed} | {_mark(d.passed)}{detail} |")
    lines += ["", "## Metrics from the event log", "", render_metrics(metrics), "",
              "Latencies here are in-process with a scripted model and mock providers, so they show instrumentation works, "
              "not production speed. Real STT/LLM/TTS latency is read from the same `latency_ms` fields during live calls.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parent.parent.parent
    argv = argv or []
    backend = "memory" if "--memory" in argv else "db"
    args = [a for a in argv if not a.startswith("--")]
    out_dir = Path(args[0]) if args else root / "reports"
    ds = load_dataset(root / "Marico_Synthetic_Data.xlsx")
    res = run_all(ds, out_dir, backend, Settings.from_env_file(root / ".env").database_url)
    for r in res["results"]:
        print(f"{r.id:7} {'PASS' if r.passed else 'FAIL'}  {r.name}" + ("" if r.passed else f"  {r.failures}"))
    for d in res["drills"]:
        print(f"{d.id:7} {'PASS' if d.passed else 'FAIL'}  {d.name}" + ("" if d.passed else f"  {d.failures}"))
    print(f"\nscenarios {sum(r.passed for r in res['results'])}/{len(res['results'])}  drills {sum(d.passed for d in res['drills'])}/{len(res['drills'])}")
    print(f"wrote {out_dir}/scenario_results.md, scenario_results.json, events.jsonl")
    return 0 if res["ok"] else 1
