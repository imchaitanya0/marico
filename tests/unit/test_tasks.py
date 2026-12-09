"""Phase 2.4: callbacks, complaints, escalation workflow, DNC, insight (CS02/06/09/10/16/19)."""
from datetime import datetime, timedelta

import pytest

from app.core.eligibility import SuppressionList
from app.core.tasks import TaskError, TaskStatus, TaskStore, TaskType

NOW = datetime(2026, 12, 9, 16, 0)


@pytest.fixture
def store(ds):
    return TaskStore(ds, SuppressionList())


def test_cs02_callback_with_requested_time_creates_task_only(store):
    t = store.create_callback("R003", "c1", NOW, due_at=datetime(2026, 12, 9, 17, 30))
    assert t.type is TaskType.CALLBACK and t.status is TaskStatus.OPEN
    assert t.due_at == datetime(2026, 12, 9, 17, 30)


def test_callback_without_time_defaults_to_next_preferred_window(store):
    # R003 prefers 15:00-17:00; asked at 16:00 so next window start is tomorrow 15:00
    t = store.create_callback("R003", "c1", NOW)
    assert t.due_at == datetime(2026, 12, 10, 15, 0)


def test_cs06_complaint_is_high_priority_with_sla(store):
    t = store.create_complaint("R003", "c1", NOW, "wrong quantity delivered last time")
    assert t.type is TaskType.COMPLAINT and t.priority == "HIGH"
    assert t.due_at == NOW + timedelta(hours=24)
    assert "wrong quantity" in t.details


def test_cs10_escalation_has_owner_queue_summary_and_sla(store):
    t = store.create_escalation("R003", "c1", NOW, reason="asked for sales rep", summary="order in progress")
    assert t.type is TaskType.ESCALATION and t.priority == "HIGH"
    assert t.owner_queue == "Delhi|Hindi"
    assert t.due_at == NOW + timedelta(hours=4)
    assert t.owner is None


def test_escalation_requires_a_reason(store):
    with pytest.raises(TaskError):
        store.create_escalation("R003", "c1", NOW, reason="", summary="x")


def test_cs16_do_not_call_creates_task_and_suppresses(ds):
    sup = SuppressionList()
    store = TaskStore(ds, sup)
    t = store.mark_dnc("R003", "c1", NOW)
    assert t.type is TaskType.DNC and sup.is_dnc("R003") is True


def test_cs19_market_insight_is_logged_without_an_order(store):
    t = store.log_insight("R003", "c1", NOW, "competitor running 10% scheme on hair oil")
    assert t.type is TaskType.INSIGHT and "competitor" in t.details


def test_task_lifecycle_open_assigned_in_progress_done(store):
    t = store.create_escalation("R003", "c1", NOW, reason="r", summary="s")
    store.assign(t.task_id, "asha")
    assert t.status is TaskStatus.ASSIGNED and t.owner == "asha"
    store.start(t.task_id)
    store.complete(t.task_id, outcome="called back, resolved")
    assert t.status is TaskStatus.DONE and t.outcome == "called back, resolved"
    assert [s for s, _ in t.history][-1] is TaskStatus.DONE


def test_illegal_transitions_raise(store):
    t = store.create_callback("R003", "c1", NOW)
    with pytest.raises(TaskError):
        store.complete(t.task_id, outcome="x")  # OPEN -> DONE not allowed
    store.cancel(t.task_id)
    with pytest.raises(TaskError):
        store.assign(t.task_id, "asha")  # cancelled is terminal


def test_unknown_task_raises(store):
    with pytest.raises(TaskError):
        store.assign("T-nope", "asha")


def test_open_tasks_are_listed_by_queue(store):
    store.create_escalation("R003", "c1", NOW, reason="r", summary="s")
    store.create_callback("R002", "c2", NOW)
    assert len(store.open_in_queue("Delhi|Hindi")) == 1
