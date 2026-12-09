"""Phase 2: transactional submission: idempotency, retries, persistence (changes.md item 3)."""
import pytest

from app.core.identity import IdentityGate
from app.core.oms import MockOMS, Outbox, OutboxError
from app.core.order import OrderBuilder, OrderStatus
from tests.helpers import FakeInventory


@pytest.fixture
def confirmed(ds):
    g = IdentityGate()
    g.record_confirmed()
    b = OrderBuilder(ds, FakeInventory(ds), g, "R003", call_id="call-9", order_id="ORD-9")
    b.add_line("P001", 15)
    return b.confirm(b.summary().version, explicit_yes=True)


def test_successful_submission_is_accepted_with_ack(confirmed):
    oms = MockOMS()
    ob = Outbox(oms)
    out = ob.submit(confirmed)
    assert out.status is OrderStatus.ACCEPTED_BY_OMS
    assert out.oms_ack_id and len(oms.received) == 1


def test_timeout_after_oms_accepted_does_not_create_a_duplicate(confirmed):
    oms = MockOMS()
    oms.fail_next("timeout_after_accept")
    out = Outbox(oms, max_attempts=3).submit(confirmed)
    assert out.status is OrderStatus.ACCEPTED_BY_OMS
    assert len(oms.received) == 1  # retry reused the idempotency key
    assert oms.calls == 2


def test_timeout_before_accept_retries_and_succeeds(confirmed):
    oms = MockOMS()
    oms.fail_next("timeout_before_accept")
    out = Outbox(oms, max_attempts=3).submit(confirmed)
    assert out.status is OrderStatus.ACCEPTED_BY_OMS and len(oms.received) == 1


def test_exhausted_retries_leave_order_pending_sync(confirmed):
    oms = MockOMS()
    oms.fail_next("timeout_before_accept", times=5)
    ob = Outbox(oms, max_attempts=2)
    out = ob.submit(confirmed)
    assert out.status is OrderStatus.PENDING_SYNC and oms.received == {}
    oms.fail_next(None)
    ob.retry_pending()
    assert ob.get("ORD-9").status is OrderStatus.ACCEPTED_BY_OMS


def test_oms_rejection_is_recorded_with_reason(confirmed):
    oms = MockOMS()
    oms.fail_next("reject")
    out = Outbox(oms).submit(confirmed)
    assert out.status is OrderStatus.REJECTED_BY_OMS and out.oms_reason


def test_resubmitting_an_accepted_order_is_a_noop(confirmed):
    oms = MockOMS()
    ob = Outbox(oms)
    ob.submit(confirmed)
    ob.submit(confirmed)
    assert len(oms.received) == 1 and oms.calls == 1


def test_draft_orders_cannot_be_submitted(ds):
    g = IdentityGate()
    g.record_confirmed()
    b = OrderBuilder(ds, FakeInventory(ds), g, "R003", call_id="c", order_id="O")
    with pytest.raises(OutboxError):
        Outbox(MockOMS()).submit(b.order)


def test_pending_orders_survive_a_restart(confirmed, tmp_path):
    path = tmp_path / "outbox.json"
    oms = MockOMS()
    oms.fail_next("timeout_before_accept", times=5)
    Outbox(oms, max_attempts=1, path=path).submit(confirmed)
    oms.fail_next(None)
    reloaded = Outbox(oms, path=path)
    assert reloaded.get("ORD-9").status is OrderStatus.PENDING_SYNC
    reloaded.retry_pending()
    assert reloaded.get("ORD-9").status is OrderStatus.ACCEPTED_BY_OMS
    assert len(oms.received) == 1


def test_oms_sees_the_idempotency_key_and_payload(confirmed):
    oms = MockOMS()
    Outbox(oms).submit(confirmed)
    key, payload = next(iter(oms.received.items()))
    assert key == "call-9:ORD-9:v" + key.split("v")[-1]
    assert payload["order_value"] == 15 * 176
