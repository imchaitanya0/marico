"""Phase 2.3: order builder, validators, confirmation gate (CS01/03/04/07/11/13/15/16/17)."""
import json
from datetime import date

import pytest

from app.core.identity import IdentityGate
from app.core.order import OrderBuilder, OrderError, OrderStatus
from tests.helpers import FakeInventory

RID, DIST = "R003", "D001"  # Friends Provisions; D001 stock: P001=134 P006=13 P007=7 P012=0


@pytest.fixture
def gate():
    g = IdentityGate()
    g.record_confirmed()
    return g


@pytest.fixture
def inv(ds):
    return FakeInventory(ds)


@pytest.fixture
def ob(ds, inv, gate):
    return OrderBuilder(ds, inv, gate, RID, call_id="call-1", order_id="ORD-1")


def code(exc_info):
    return exc_info.value.code


# ---- happy path (CS01) -----------------------------------------------------
def test_cs01_capture_summarise_confirm(ob):
    ob.add_line("P001", 15)
    s = ob.summary()
    assert s.total == 15 * 176 and s.lines[0].line_value == 2640
    order = ob.confirm(s.version, explicit_yes=True)
    assert order.status is OrderStatus.CONFIRMED


def test_total_uses_billing_price_not_mrp(ob):
    ob.add_line("P002", 10)
    assert ob.summary().total == 10 * 84  # MRP is 105


def test_saffola_gold_ten_litres_is_ten_units(ob):
    ob.add_line("P006", 10, unit="litre")
    assert ob.summary().lines[0].qty == 10
    assert ob.summary().total == 1680


# ---- stock (CS03, CS13) ----------------------------------------------------
def test_cs03_out_of_stock_sku_is_rejected(ob):
    with pytest.raises(OrderError) as e:
        ob.add_line("P012", 1)
    assert code(e) == "EXCEEDS_STOCK" and e.value.details["available"] == 0
    assert ob.summary().lines == ()


def test_cs13_quantity_above_stock_reports_availability(ob):
    with pytest.raises(OrderError) as e:
        ob.add_line("P007", 10)
    assert code(e) == "EXCEEDS_STOCK" and e.value.details["available"] == 7
    assert ob.summary().lines == ()


def test_exactly_available_stock_is_allowed(ob):
    ob.add_line("P007", 7)
    assert ob.summary().lines[0].qty == 7


def test_stock_dropping_before_confirm_blocks_confirmation(ob, inv):
    ob.add_line("P006", 10)
    v = ob.summary().version
    inv.set(DIST, "P006", 4)
    with pytest.raises(OrderError) as e:
        ob.confirm(v, explicit_yes=True)
    assert code(e) == "EXCEEDS_STOCK"
    assert ob.status is OrderStatus.DRAFT


# ---- units and quantities (CS07, CS11) ------------------------------------
@pytest.mark.parametrize("unit", ["box", "boxes", "carton", "case", "dozen"])
def test_cs07_box_units_need_clarification(ob, unit):
    with pytest.raises(OrderError) as e:
        ob.add_line("P001", 2, unit=unit)
    assert code(e) == "UNIT_CLARIFICATION_REQUIRED"
    assert ob.summary().lines == ()


def test_litres_on_a_five_litre_pack_are_not_guessed(ob):
    with pytest.raises(OrderError) as e:
        ob.add_line("P007", 10, unit="litre")
    assert code(e) == "UNIT_CLARIFICATION_REQUIRED"


@pytest.mark.parametrize("bad", [0, -3, 2.5, None, "few", True])
def test_cs11_invalid_quantities_are_rejected(ob, bad):
    with pytest.raises(OrderError) as e:
        ob.add_line("P001", bad)
    assert code(e) == "INVALID_QUANTITY"


def test_unknown_sku_is_rejected(ob):
    with pytest.raises(OrderError) as e:
        ob.add_line("P999", 1)
    assert code(e) == "UNKNOWN_SKU"


def test_duplicate_line_must_use_update(ob):
    ob.add_line("P001", 5)
    with pytest.raises(OrderError) as e:
        ob.add_line("P001", 5)
    assert code(e) == "DUPLICATE_LINE"


# ---- edits (CS04, CS17) ----------------------------------------------------
def test_cs04_quantity_change_keeps_only_latest(ob):
    ob.add_line("P001", 10)
    ob.update_line("P001", 15)
    s = ob.summary()
    assert len(s.lines) == 1 and s.lines[0].qty == 15


def test_update_is_stock_checked_too(ob):
    ob.add_line("P007", 3)
    with pytest.raises(OrderError) as e:
        ob.update_line("P007", 8)
    assert code(e) == "EXCEEDS_STOCK"
    assert ob.summary().lines[0].qty == 3


def test_remove_line_and_missing_line(ob):
    ob.add_line("P001", 5)
    ob.remove_line("P001")
    assert ob.summary().lines == ()
    with pytest.raises(OrderError) as e:
        ob.remove_line("P001")
    assert code(e) == "NO_SUCH_LINE"


def test_cs17_correction_bumps_version_and_old_version_cannot_confirm(ob):
    ob.add_line("P001", 10)
    old = ob.summary().version
    ob.update_line("P001", 12)
    new = ob.summary().version
    assert new > old
    with pytest.raises(OrderError) as e:
        ob.confirm(old, explicit_yes=True)
    assert code(e) == "STALE_VERSION"
    assert ob.confirm(new, explicit_yes=True).lines["P001"].qty == 12


# ---- confirmation gate -----------------------------------------------------
def test_confirmation_requires_explicit_yes(ob):
    ob.add_line("P001", 5)
    with pytest.raises(OrderError) as e:
        ob.confirm(ob.summary().version, explicit_yes=False)
    assert code(e) == "NOT_EXPLICIT" and ob.status is OrderStatus.DRAFT


def test_empty_order_cannot_be_confirmed(ob):
    with pytest.raises(OrderError) as e:
        ob.confirm(ob.summary().version, explicit_yes=True)
    assert code(e) == "EMPTY_ORDER"


def test_confirmed_order_is_frozen(ob):
    ob.add_line("P001", 5)
    ob.confirm(ob.summary().version, explicit_yes=True)
    with pytest.raises(OrderError) as e:
        ob.add_line("P002", 1)
    assert code(e) == "NOT_DRAFT"


def test_cancel_marks_draft_cancelled_and_blocks_confirm(ob):
    ob.add_line("P001", 5)
    ob.cancel("call dropped")
    assert ob.status is OrderStatus.CANCELLED
    with pytest.raises(OrderError):
        ob.confirm(ob.summary().version, explicit_yes=True)


# ---- identity and DNC (CS15, CS16) ----------------------------------------
def test_cs15_unverified_identity_blocks_all_order_actions(ds, inv):
    b = OrderBuilder(ds, inv, IdentityGate(), RID, call_id="c")
    with pytest.raises(OrderError) as e:
        b.add_line("P001", 1)
    assert code(e) == "IDENTITY_NOT_VERIFIED"


def test_cs16_dnc_retailer_cannot_start_an_order(ds, inv, gate):
    with pytest.raises(OrderError) as e:
        OrderBuilder(ds, inv, gate, "R001", call_id="c")
    assert code(e) == "DNC_BLOCKED"


# ---- freshness and idempotency --------------------------------------------
def test_stale_snapshot_marks_order_subject_to_distributor_confirmation(ob):
    ob.add_line("P001", 5)
    order = ob.confirm(ob.summary().version, explicit_yes=True)
    assert order.subject_to_distributor_confirmation is True
    assert order.stock_as_of == date(2026, 11, 20)


def test_fresh_snapshot_is_not_flagged(ds, gate):
    inv = FakeInventory(ds, as_of=date(2026, 12, 8), stale=False)
    b = OrderBuilder(ds, inv, gate, RID, call_id="c", order_id="O")
    b.add_line("P001", 5)
    assert b.confirm(b.summary().version, explicit_yes=True).subject_to_distributor_confirmation is False


def test_idempotency_key_is_call_order_version(ob):
    ob.add_line("P001", 5)
    v = ob.summary().version
    assert ob.confirm(v, explicit_yes=True).idempotency_key == f"call-1:ORD-1:v{v}"


def test_order_record_is_structured_json_without_reservation_claim(ob):
    ob.add_line("P001", 15)
    ob.add_line("P006", 10, unit="litre")
    d = ob.confirm(ob.summary().version, explicit_yes=True).to_dict()
    json.dumps(d)
    assert d["retailer_id"] == RID and d["distributor_id"] == DIST
    assert d["order_value"] == 2640 + 1680
    assert d["confirmation_status"] == "CONFIRMED"
    assert d["stock_reserved"] is False
    assert {l["sku"] for l in d["lines"]} == {"P001", "P006"}
