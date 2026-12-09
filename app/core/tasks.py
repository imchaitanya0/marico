"""Task lifecycle for callbacks, complaints, escalations, DNC and insights
(architecture.md 13.5, 13.7). Tasks never touch orders."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum

from app.core.data import Dataset
from app.core.eligibility import SuppressionList


class TaskError(Exception):
    pass


class TaskType(str, Enum):
    CALLBACK = "CALLBACK"
    COMPLAINT = "COMPLAINT"
    ESCALATION = "ESCALATION"
    DNC = "DNC"
    INSIGHT = "INSIGHT"


class TaskStatus(str, Enum):
    OPEN = "OPEN"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


_ALLOWED = {
    TaskStatus.OPEN: {TaskStatus.ASSIGNED, TaskStatus.CANCELLED},
    TaskStatus.ASSIGNED: {TaskStatus.IN_PROGRESS, TaskStatus.CANCELLED},
    TaskStatus.IN_PROGRESS: {TaskStatus.DONE, TaskStatus.CANCELLED},
    TaskStatus.DONE: set(),
    TaskStatus.CANCELLED: set(),
}
_ACTIVE = {TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS}


@dataclass
class Task:
    task_id: str
    type: TaskType
    retailer_id: str
    call_id: str
    priority: str
    reason: str
    details: str
    due_at: datetime | None
    owner_queue: str
    created_at: datetime
    status: TaskStatus = TaskStatus.OPEN
    owner: str | None = None
    outcome: str | None = None
    history: list = field(default_factory=list)


class TaskStore:
    ESCALATION_SLA = timedelta(hours=4)
    COMPLAINT_SLA = timedelta(hours=24)

    def __init__(self, ds: Dataset, suppression: SuppressionList, repo=None):
        """`repo` (optional, e.g. DbTaskRepo) loads existing tasks and persists every change."""
        self._ds, self._sup, self._repo = ds, suppression, repo
        self._tasks: dict[str, Task] = {}
        start = 1
        if repo is not None:
            for t in repo.load_all():
                self._tasks[t.task_id] = t
                start = max(start, int(t.task_id.split("-")[1]) + 1)
        self._ids = itertools.count(start)

    def _persist(self, t: Task) -> None:
        if self._repo is not None:
            self._repo.save(t)

    def _new(self, type_, retailer_id, call_id, now, priority, reason, details, due_at) -> Task:
        r = self._ds.retailers.get(retailer_id)
        if r is None:
            raise TaskError(f"unknown retailer {retailer_id}")
        t = Task(
            f"T-{next(self._ids):05d}", type_, retailer_id, call_id, priority, reason, details,
            due_at, f"{r.state}|{r.language}", now,
        )
        t.history.append((TaskStatus.OPEN, now))
        self._tasks[t.task_id] = t
        self._persist(t)
        return t

    def create_callback(self, retailer_id, call_id, now, due_at: datetime | None = None, note: str = "") -> Task:
        if due_at is None:
            start = self._ds.preferences[retailer_id].window_start
            due_at = datetime.combine(now.date(), start)
            if due_at <= now:
                due_at += timedelta(days=1)
        return self._new(TaskType.CALLBACK, retailer_id, call_id, now, "NORMAL", "callback requested", note, due_at)

    def create_complaint(self, retailer_id, call_id, now, details: str) -> Task:
        return self._new(TaskType.COMPLAINT, retailer_id, call_id, now, "HIGH", "complaint", details, now + self.COMPLAINT_SLA)

    def create_escalation(self, retailer_id, call_id, now, reason: str, summary: str) -> Task:
        if not reason.strip():
            raise TaskError("escalation requires a reason")
        return self._new(TaskType.ESCALATION, retailer_id, call_id, now, "HIGH", reason, summary, now + self.ESCALATION_SLA)

    def mark_dnc(self, retailer_id, call_id, now) -> Task:
        self._sup.add_dnc(retailer_id)
        return self._new(TaskType.DNC, retailer_id, call_id, now, "NORMAL", "retailer asked not to be called", "", None)

    def log_insight(self, retailer_id, call_id, now, details: str) -> Task:
        return self._new(TaskType.INSIGHT, retailer_id, call_id, now, "LOW", "market insight", details, None)

    # ---- lifecycle ----------------------------------------------------
    def _get(self, task_id: str) -> Task:
        t = self._tasks.get(task_id)
        if t is None:
            raise TaskError(f"unknown task {task_id}")
        return t

    def _move(self, task_id: str, to: TaskStatus) -> Task:
        t = self._get(task_id)
        if to not in _ALLOWED[t.status]:
            raise TaskError(f"illegal transition {t.status.value} -> {to.value}")
        t.status = to
        t.history.append((to, datetime.now()))
        self._persist(t)
        return t

    def assign(self, task_id: str, owner: str) -> Task:
        t = self._move(task_id, TaskStatus.ASSIGNED)
        t.owner = owner
        self._persist(t)
        return t

    def start(self, task_id: str) -> Task:
        return self._move(task_id, TaskStatus.IN_PROGRESS)

    def complete(self, task_id: str, outcome: str) -> Task:
        t = self._move(task_id, TaskStatus.DONE)
        t.outcome = outcome
        self._persist(t)
        return t

    def cancel(self, task_id: str) -> Task:
        return self._move(task_id, TaskStatus.CANCELLED)

    def all(self) -> list[Task]:
        return list(self._tasks.values())

    def open_in_queue(self, queue: str) -> list[Task]:
        return [t for t in self._tasks.values() if t.owner_queue == queue and t.status in _ACTIVE]
