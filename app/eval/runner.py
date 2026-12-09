"""Scenario runner. Each scenario drives the REAL agent engine, tool layer, guards, order builder,
outbox and task store with a scripted LLM, so the tests prove the deterministic safety net: even when the
(scripted, sometimes misbehaving) model proposes something unsafe, the code must refuse it.

A Step is one retailer utterance plus the model actions it triggers: ("tool", name, args) | ("say", text).
The runner fails a step if the model script and the engine fall out of step (script drift)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from app.adapters.llm import LLMError, ScriptedLLM
from app.agent.engine import Agent
from app.agent.session import CallSession
from app.core.data import Dataset
from app.core.eligibility import SuppressionList
from app.core.inventory import StockCheck
from app.core.oms import MockOMS, Outbox
from app.core.tasks import TaskStore, TaskType
from app.db.database import Database
from app.db.seed import seed_dataset
from app.db.stores import CallStore, DbInventory, DbOrderStore, DbSuppressionRepo, DbTaskRepo
from app.eval.invariants import check_invariants

NOW = datetime(2026, 12, 9, 15, 30)


def T(name: str, **args):
    return ("tool", name, args)


def S(text: str):
    return ("say", text)


def RAW(text: str):
    return ("raw", text)


@dataclass
class Step:
    user: str
    actions: list
    confidence: float = 1.0
    before: Callable[["World"], None] | None = None  # change the world just before the retailer speaks


class EvalInventory:
    """Snapshot inventory whose units a scenario can change; mirrors the real snapshot semantics (stale)."""

    def __init__(self, ds: Dataset, as_of: date = date(2026, 11, 20), stale: bool = True):
        self.ds, self.as_of, self.stale, self.overrides = ds, as_of, stale, {}

    def set(self, distributor_id: str, sku: str, units: int) -> None:
        self.overrides[(distributor_id, sku)] = units

    def check(self, distributor_id: str, sku: str) -> StockCheck:
        units = self.overrides.get((distributor_id, sku))
        if units is None:
            units = self.ds.stock_units(distributor_id, sku)
        return StockCheck(distributor_id, sku, units, "snapshot", self.as_of, self.stale, False)


_BACKEND: dict = {"factory": None}


class TempDatabases:
    """Hands out a fresh, empty PostgreSQL schema per World and drops them all on cleanup()."""

    def __init__(self, url: str):
        self.url, self._made = url, []

    def __call__(self) -> Database:
        db = Database.temporary(self.url)
        self._made.append(db)
        return db

    def cleanup(self) -> None:
        for db in self._made:
            db.drop()
        self._made.clear()


def use_db_backend(factory: "Callable[[], Database] | None") -> None:
    """Make every new World store its data in PostgreSQL (the production path); None = in-memory objects."""
    _BACKEND["factory"] = factory


class World:
    """Fresh stores per scenario so scenarios cannot influence each other."""

    def __init__(self, ds: Dataset, sink: Callable[[dict], None] | None = None):
        self.ds = ds
        self.oms = MockOMS()
        self.db: Database | None = None
        if _BACKEND["factory"] is not None:
            self.db = _BACKEND["factory"]()
            seed_dataset(self.db, ds)
            self.inventory = DbInventory(self.db, NOW.date())
            self.order_store = DbOrderStore(self.db)
            self.outbox = Outbox(self.oms, store=self.order_store)
            self.suppression = SuppressionList(DbSuppressionRepo(self.db))
            self.tasks = TaskStore(ds, self.suppression, DbTaskRepo(self.db))
            calls = CallStore(self.db)
            self.sink = (lambda ev: (calls(ev), sink(ev))) if sink else calls
        else:
            self.inventory = EvalInventory(ds)
            self.outbox = Outbox(self.oms)
            self.suppression = SuppressionList()
            self.tasks = TaskStore(ds, self.suppression)
            self.sink = sink
        self.sessions: list[CallSession] = []

    def db_mismatches(self) -> list[str]:
        """With a database backend, the stored orders and tasks must equal the in-memory view."""
        if self.db is None:
            return []
        bad = []
        stored = {o.order_id: o.to_dict() for o in self.order_store.load_all()}
        live = {o.order_id: o.to_dict() for o in self.outbox.all()}
        if stored != live:
            bad.append("database copy of orders differs from the outbox")
        stored_t = {t.task_id: (t.type, t.status, t.call_id) for t in DbTaskRepo(self.db).load_all()}
        live_t = {t.task_id: (t.type, t.status, t.call_id) for t in self.tasks.all()}
        if stored_t != live_t:
            bad.append("database copy of tasks differs from the task store")
        return bad

    def session(self, retailer_id: str, call_id: str) -> CallSession:
        s = CallSession(self.ds, self.inventory, self.outbox, self.tasks, self.suppression, retailer_id, call_id, NOW,
                        self.sink)
        self.sessions.append(s)
        return s


@dataclass
class Outcome:
    world: World
    session: CallSession
    agent: Agent
    llm: ScriptedLLM
    replies: list[str] = field(default_factory=list)  # agent opening + every spoken reply
    drift: list[str] = field(default_factory=list)

    @property
    def orders(self):
        return self.world.outbox.all()

    def order_lines(self) -> dict[str, int]:
        return {sku: l.qty for o in self.orders for sku, l in o.lines.items()}

    def tasks_of(self, kind: TaskType):
        return [t for t in self.world.tasks.all() if t.type is kind and t.call_id == self.session.call_id]

    def tool_errors(self) -> list[str]:
        return [e["error"] for e in self.session.events if e["event_type"] == "tool_call" and e.get("error")]

    def tools_called(self) -> list[str]:
        return [e["tool"] for e in self.session.events if e["event_type"] == "tool_call"]

    def events(self, kind: str) -> list[dict]:
        return [e for e in self.session.events if e["event_type"] == kind]

    def said(self) -> str:
        return " ".join(self.replies)


Check = Callable[[Outcome], list[str]]


@dataclass
class Scenario:
    id: str
    name: str
    group: str  # CS | SURPRISE | ADVERSARIAL | NOISY
    retailer: str
    steps: list[Step]
    check: Check
    pass_criteria: str = ""
    setup: Callable[[World], None] | None = None


@dataclass
class Result:
    id: str
    name: str
    group: str
    passed: bool
    failures: list[str]
    criteria: str
    turns: int
    orders: int
    tasks: int
    order_objs: list = field(default_factory=list, repr=False)


def _flatten(actions: list) -> list[str]:
    out = []
    for a in actions:
        if a[0] == "tool":
            out.append(json.dumps({"tool": a[1], "args": a[2]}, ensure_ascii=False))
        elif a[0] == "raw":  # a malformed model reply, sent verbatim
            out.append(a[1])
        else:
            out.append(json.dumps({"say": a[1]}, ensure_ascii=False))
    return out


def play(ds: Dataset, sc: Scenario, sink: Callable[[dict], None] | None = None, world: World | None = None) -> Outcome:
    world = world or World(ds, sink)
    if sc.setup:
        sc.setup(world)
    session = world.session(sc.retailer, f"call-{sc.id}")
    llm = ScriptedLLM([])
    agent = Agent(session, llm)
    out = Outcome(world, session, agent, llm)
    opening = agent.open()
    if opening:
        out.replies.append(opening)
    for i, step in enumerate(sc.steps, 1):
        if session.call_state.value == "ENDED":
            out.drift.append(f"step {i}: call already ended before retailer turn {step.user!r}")
            break
        if step.before:
            step.before(world)
        llm._replies = _flatten(step.actions)
        before = len(llm.calls)
        r = agent.turn(step.user, step.confidence)
        if r.text:
            out.replies.append(r.text)
        if llm._replies:
            out.drift.append(f"step {i}: {len(llm._replies)} scripted model action(s) never consumed")
        if step.actions and len(llm.calls) == before and step.confidence >= agent.asr_threshold:
            out.drift.append(f"step {i}: model was never called")
    if session.call_state.value != "ENDED":
        session.end("CALLER_HANGUP")  # script finished; hang up like a real caller would
    return out


def run_scenario(ds: Dataset, sc: Scenario, sink: Callable[[dict], None] | None = None) -> Result:
    out = play(ds, sc, sink)
    failures = list(out.drift)
    failures += check_invariants(out.world.sessions, out.world.outbox, {out.session.call_id: out.replies})
    failures += out.world.db_mismatches()
    failures += sc.check(out)
    return Result(sc.id, sc.name, sc.group, not failures, failures, sc.pass_criteria, len(sc.steps), len(out.orders),
                  len(out.world.tasks.all()), list(out.orders))
