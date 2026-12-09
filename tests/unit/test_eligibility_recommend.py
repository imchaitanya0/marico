"""Phase 2.1/2.2: call eligibility, retries, priority, recommendations, cross-sell."""
from datetime import datetime, timedelta

import pytest

from app.core.eligibility import (
    Attempt,
    ContactPolicy,
    SuppressionList,
    build_call_list,
    can_call,
    next_retry_time,
    priority_score,
)
from app.core.recommend import cross_sell, recommend, suggest_quantity
from tests.helpers import TODAY, FakeInventory

IN_WINDOW = datetime(2026, 12, 9, 17, 30)  # R002 window is 17:00-19:00


def ok(ds, rid="R002", now=IN_WINDOW, attempts=(), sup=None, policy=None):
    return can_call(ds, sup or SuppressionList(), list(attempts), rid, now, policy or ContactPolicy())


# ---- eligibility -----------------------------------------------------------
def test_eligible_retailer_in_window_is_allowed(ds):
    d = ok(ds)
    assert d.allowed and d.reason == "OK"


def test_dnc_retailer_is_never_called(ds):
    assert ok(ds, "R001", datetime(2026, 12, 9, 15, 30)).reason == "DNC"


def test_unknown_retailer_is_blocked(ds):
    assert ok(ds, "R999").reason == "UNKNOWN_RETAILER"


def test_outside_calling_window_is_blocked(ds):
    assert ok(ds, now=datetime(2026, 12, 9, 10, 0)).reason == "OUTSIDE_WINDOW"


def test_runtime_dnc_blocks_calls(ds):
    sup = SuppressionList()
    sup.add_dnc("R002")
    assert ok(ds, sup=sup).reason == "DNC"


def test_refusal_suppression_expires(ds):
    sup = SuppressionList()
    sup.suppress_until("R002", datetime(2026, 12, 16, 0, 0))
    assert ok(ds, sup=sup).reason == "SUPPRESSED"
    assert ok(ds, now=datetime(2026, 12, 16, 17, 30), sup=sup).allowed


def test_daily_attempt_limit(ds):
    a = [Attempt("R002", datetime(2026, 12, 9, 12, 0) + timedelta(hours=i), "NO_ANSWER") for i in range(2)]
    assert ok(ds, attempts=a).reason == "DAILY_LIMIT"


def test_weekly_attempt_limit(ds):
    a = [Attempt("R002", datetime(2026, 12, 9, 17, 30) - timedelta(days=d), "NO_ANSWER") for d in (1, 2, 3, 4)]
    assert ok(ds, attempts=a).reason == "WEEKLY_LIMIT"


def test_retry_too_soon_after_no_answer_then_allowed(ds):
    a = [Attempt("R002", IN_WINDOW - timedelta(minutes=20), "NO_ANSWER")]
    assert ok(ds, attempts=a).reason == "RETRY_TOO_SOON"
    assert ok(ds, now=IN_WINDOW + timedelta(minutes=45), attempts=a).allowed


def test_completed_call_today_blocks_another_call(ds):
    a = [Attempt("R002", IN_WINDOW - timedelta(hours=1), "COMPLETED")]
    assert ok(ds, attempts=a).reason == "ALREADY_CONTACTED_TODAY"


def test_next_retry_time_by_outcome():
    p = ContactPolicy()
    assert next_retry_time("NO_ANSWER", IN_WINDOW, p) == IN_WINDOW + timedelta(minutes=p.retry_delay_minutes)
    assert next_retry_time("BUSY", IN_WINDOW, p) == IN_WINDOW + timedelta(minutes=p.retry_delay_minutes)
    assert next_retry_time("COMPLETED", IN_WINDOW, p) is None
    assert next_retry_time("REFUSED", IN_WINDOW, p) is None


# ---- priority and call list -------------------------------------------------
def test_priority_is_value_times_overdue_ratio(ds):
    # R003: most recent order 7 days ago, cycle 12 days, typical value 4813
    assert priority_score(ds, "R003") == pytest.approx(4813 * 7 / 12)
    assert priority_score(ds, "R002") == pytest.approx(3555 * 16 / 27)


def test_priority_overdue_ratio_is_capped(ds):
    assert priority_score(ds, "R003", overdue_cap=0.5) == pytest.approx(4813 * 0.5)


def test_call_list_excludes_dnc_and_outside_window_and_is_sorted(ds):
    now = datetime(2026, 12, 9, 17, 30)
    lst = build_call_list(ds, SuppressionList(), [], now, ContactPolicy())
    ids = [c.retailer_id for c in lst]
    assert ids and not ({"R001", "R025", "R082"} & set(ids))
    assert all(ds.preferences[i].in_window(now.time()) for i in ids)
    scores = [c.score for c in lst]
    assert scores == sorted(scores, reverse=True)


def test_call_list_honours_limit(ds):
    now = datetime(2026, 12, 9, 17, 30)
    assert len(build_call_list(ds, SuppressionList(), [], now, ContactPolicy(), limit=3)) == 3


# ---- quantity suggestion ----------------------------------------------------
@pytest.mark.parametrize(
    "last,avg,stock,expected",
    [(9, 12, 13, 11), (15, 16, 13, 13), (2, 4, 6, 3), (1, 1, 50, 1), (5, 5, 0, 0)],
)
def test_suggest_quantity(last, avg, stock, expected):
    assert suggest_quantity(last, avg, stock) == expected


# ---- recommendations --------------------------------------------------------
def test_recommendations_are_overdue_in_stock_preferred_brand_first(ds):
    inv = FakeInventory(ds)
    recs = recommend(ds, inv, "R002", TODAY)
    assert recs[0].sku == "P005"  # Parachute is a preferred brand and overdue (42 of 27 days)
    assert recs[0].suggested_qty == 9
    assert all(r.stock_units > 0 for r in recs)
    assert "P002" not in [r.sku for r in recs]  # ordered 16 days ago: not due yet


def test_recommendation_quantity_never_exceeds_stock(ds):
    recs = {r.sku: r for r in recommend(ds, FakeInventory(ds), "R003", TODAY)}
    assert recs["P009"].suggested_qty == 13 and recs["P009"].stock_units == 13


def test_out_of_stock_sku_is_never_recommended(ds):
    inv = FakeInventory(ds, {("D001", "P005"): 0})
    assert "P005" not in [r.sku for r in recommend(ds, inv, "R002", TODAY)]


def test_recommendations_are_capped(ds):
    assert len(recommend(ds, FakeInventory(ds), "R002", TODAY, max_items=3)) == 3


def test_dnc_retailer_gets_no_recommendations(ds):
    assert recommend(ds, FakeInventory(ds), "R001", TODAY) == []


# ---- cross-sell -------------------------------------------------------------
def test_cs14_cross_sell_is_a_single_relevant_in_stock_item(ds):
    rec = cross_sell(ds, FakeInventory(ds), "R003", set(), TODAY)
    assert rec.sku == "P014" and rec.suggested_qty == 17  # history-backed Set Wet, stock 41


def test_cross_sell_skips_items_already_in_order(ds):
    assert cross_sell(ds, FakeInventory(ds), "R003", {"P014"}, TODAY).sku == "P015"


def test_cross_sell_skips_out_of_stock_items(ds):
    inv = FakeInventory(ds, {("D001", "P014"): 0})
    assert cross_sell(ds, inv, "R003", set(), TODAY).sku == "P015"


def test_no_clear_opportunity_means_no_cross_sell(ds):
    assert cross_sell(ds, FakeInventory(ds), "R002", set(), TODAY) is None


def test_saffola_gold_replenishment_targets_a_gold_sku(ds):
    dist = ds.retailers["R005"].distributor_id
    inv = FakeInventory(ds, {(dist, "P006"): 50, (dist, "P007"): 50})
    assert cross_sell(ds, inv, "R005", set(), TODAY).sku in {"P006", "P007"}
