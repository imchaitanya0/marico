"""Phase 2: inventory freshness, catalogue resolution (CS12), identity gate (CS15)."""
from datetime import date

import pytest

from app.core.catalogue import AmbiguousProduct, UnknownProduct, resolve, search
from app.core.identity import (
    IdentityGate,
    IdentityNotVerified,
    IdentityStatus,
    full_context,
    greeting_context,
)
from app.core.inventory import InventoryError, SnapshotInventory

TODAY = date(2026, 12, 9)


# ---- inventory -------------------------------------------------------------
def test_stock_check_reports_units_source_and_snapshot_date(ds):
    c = SnapshotInventory(ds, today=TODAY).check("D001", "P006")
    assert (c.units, c.source, c.as_of) == (13, "snapshot", date(2026, 11, 20))


def test_old_snapshot_is_marked_stale(ds):
    assert SnapshotInventory(ds, today=TODAY, max_age_days=2).check("D001", "P006").stale is True


def test_fresh_snapshot_is_not_stale(ds):
    inv = SnapshotInventory(ds, today=date(2026, 11, 21), max_age_days=2)
    assert inv.check("D001", "P006").stale is False


def test_snapshot_never_claims_a_reservation(ds):
    assert SnapshotInventory(ds, today=TODAY).check("D001", "P001").reserved is False


def test_unknown_stock_record_raises_inventory_error(ds):
    with pytest.raises(InventoryError):
        SnapshotInventory(ds, today=TODAY).check("D999", "P001")


# ---- catalogue -------------------------------------------------------------
def test_resolve_exact_pack(ds):
    assert resolve(ds, "Parachute 500 ml").sku == "P001"
    assert resolve(ds, "saffola gold 1 litre").sku == "P006"
    assert resolve(ds, "Saffola Gold 5 litre").sku == "P007"


def test_cs12_small_bottle_is_ambiguous(ds):
    with pytest.raises(AmbiguousProduct) as e:
        resolve(ds, "Parachute small bottle")
    assert {"P002", "P004"} <= {p.sku for p in e.value.candidates}


def test_brand_and_name_without_pack_is_ambiguous(ds):
    with pytest.raises(AmbiguousProduct):
        resolve(ds, "saffola gold")


def test_unknown_product_raises(ds):
    with pytest.raises(UnknownProduct):
        resolve(ds, "xyz toothpaste")


def test_search_is_case_and_spacing_insensitive(ds):
    assert [p.sku for p in search(ds, "PARACHUTE 500ML")] == ["P001"]


# ---- identity --------------------------------------------------------------
def test_gate_starts_unverified():
    assert IdentityGate().status is IdentityStatus.UNVERIFIED


def test_confirmation_verifies():
    g = IdentityGate()
    g.record_confirmed()
    assert g.status is IdentityStatus.VERIFIED
    g.require_verified()  # does not raise


def test_require_verified_blocks_before_confirmation():
    with pytest.raises(IdentityNotVerified):
        IdentityGate().require_verified()


def test_cs15_wrong_person_fails_immediately():
    g = IdentityGate()
    g.record_denied()
    assert g.status is IdentityStatus.FAILED
    with pytest.raises(IdentityNotVerified):
        g.require_verified()


def test_unclear_answers_fail_after_max_attempts():
    g = IdentityGate(max_attempts=2)
    g.record_unclear()
    assert g.status is IdentityStatus.UNVERIFIED
    g.record_unclear()
    assert g.status is IdentityStatus.FAILED


def test_failed_gate_cannot_be_verified_later():
    g = IdentityGate()
    g.record_denied()
    g.record_confirmed()
    assert g.status is IdentityStatus.FAILED


def test_greeting_context_exposes_no_purchase_data(ds):
    ctx = greeting_context(ds, "R003")
    assert ctx.shop_name == "Friends Provisions"
    assert ctx.language == "Hindi"
    assert not hasattr(ctx, "history") and not hasattr(ctx, "typical_order_value")


def test_full_context_requires_verification(ds):
    with pytest.raises(IdentityNotVerified):
        full_context(ds, IdentityGate(), "R003")


def test_full_context_after_verification_has_history_and_prefs(ds):
    g = IdentityGate()
    g.record_confirmed()
    ctx = full_context(ds, g, "R003")
    assert len(ctx.history) == 10
    assert ctx.preference.frequency_days == 12
