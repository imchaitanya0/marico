"""Offline demo: replay a scenario through the REAL agent engine, tool layer, order state machine and PostgreSQL, with a
scripted model and no internet (no Gemini, no Sarvam). Use it when the network or a provider fails during the demo.

Run: .venv/bin/python scripts/demo_offline.py [SCENARIO_ID ...]      e.g. CS01 SC1 SC5
     .venv/bin/python scripts/demo_offline.py --list
Default: CS01 (happy path)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings
from app.core.data import load_dataset
from app.db.devserver import resolve_url
from app.eval.runner import TempDatabases, play, use_db_backend
from app.eval.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent


def show(sc, temps, ds):
    use_db_backend(temps)
    out = play(ds, sc)
    print("OFFLINE REPLAY: the engine, tools, guards, order rules and PostgreSQL are real; the model's replies are scripted (no live AI).")
    print(f"\n{'=' * 78}\n{sc.id}  {sc.name}   (retailer {sc.retailer}, language {out.session.retailer.language})\n{'=' * 78}")
    agent_lines = iter(out.replies)
    print(f"AGENT   : {next(agent_lines)}")
    tools_by_turn, current = [], []
    for e in out.session.events:
        if e["event_type"] == "tool_call":
            current.append(f"{e['tool']}{' -> ' + e['error'] if e.get('error') else ''}")
        elif e["event_type"] == "turn":
            tools_by_turn.append(current)
            current = []
    for step, tools in zip(sc.steps, tools_by_turn + [[]] * len(sc.steps)):
        print(f"RETAILER: {step.user}" + (f"   [speech confidence {step.confidence}]" if step.confidence < 1 else ""))
        if tools:
            print(f"          (tools: {', '.join(tools)})")
        reply = next(agent_lines, None)
        if reply:
            print(f"AGENT   : {reply}")
    print("-" * 78)
    print(f"call ended: {out.session.end_reason}   language now: {out.session.language}")
    for o in out.orders:
        print("ORDER JSON:", json.dumps(o.to_dict(), ensure_ascii=False))
    for t in out.world.tasks.all():
        print(f"TASK: {t.type.value} priority={t.priority} due={t.due_at} reason={t.reason!r}")
    if not out.orders and not out.world.tasks.all():
        print("No order and no task created.")


def main(argv):
    if "--list" in argv:
        for s in SCENARIOS:
            print(f"{s.id:7} {s.name}")
        return 0
    ds = load_dataset(ROOT / "Marico_Synthetic_Data.xlsx")
    temps = TempDatabases(resolve_url(Settings.from_env_file(ROOT / ".env").database_url, ROOT / ".pgdata"))
    wanted = argv or ["CS01"]
    by_id = {s.id: s for s in SCENARIOS}
    try:
        for sid in wanted:
            if sid not in by_id:
                print(f"unknown scenario {sid}; use --list")
                return 1
            show(by_id[sid], temps, ds)
    finally:
        use_db_backend(None)
        temps.cleanup()
    return 0


sys.exit(main(sys.argv[1:]))
