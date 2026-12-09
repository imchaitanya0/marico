"""Phase 1.2: data layer. Encodes the findings from the workbook profiling."""
from datetime import date, time

import openpyxl
import pytest

from app.core.data import DataError, load_dataset


# ---- shape -----------------------------------------------------------------
def test_record_counts_match_the_workbook(ds):
    assert len(ds.retailers) == 100
    assert len(ds.products) == 20
    assert len(ds.preferences) == 100
    assert len(ds.history) == 1000
    assert len(ds.stock) == 200  # 10 distributors x 20 SKUs (README says 100)
    assert len(ds.scenarios) == 19  # README says 20; CS20 is missing


def test_retailer_fields_are_typed(ds):
    r = ds.retailers["R002"]
    assert r.distributor_id == "D001"
    assert r.language == "Hindi"
    assert isinstance(r.estimated_monthly_sales, float)


# ---- do-not-call -----------------------------------------------------------
def test_dnc_retailers_are_exactly_the_three_flagged(ds):
    assert ds.dnc_retailer_ids == frozenset({"R001", "R025", "R082"})


def test_the_briefs_example_retailer_is_dnc(ds):
    assert ds.is_dnc("R001") is True
    assert ds.is_dnc("R002") is False


def test_is_dnc_unknown_retailer_fails_closed(ds):
    # unknown retailer must be treated as not callable, never as callable
    assert ds.is_dnc("R999") is True


# ---- pricing ---------------------------------------------------------------
def test_billing_price_is_distinct_from_mrp(ds):
    p = ds.products["P001"]
    assert p.billing_price == 176
    assert p.mrp == 220


def test_billing_price_is_always_below_mrp(ds):
    assert all(p.billing_price < p.mrp for p in ds.products.values())


def test_saffola_gold_is_sold_as_one_litre_packs(ds):
    assert ds.products["P006"].selling_unit == "1-litre pack"
    assert ds.products["P007"].selling_unit == "5-litre pack"


# ---- inventory -------------------------------------------------------------
def test_stock_units_lookup_uses_distributor_and_sku(ds):
    assert ds.stock_units("D001", "P012") == 0
    assert ds.stock_units("D001", "P001") == 134


def test_stock_units_unknown_key_raises(ds):
    with pytest.raises(KeyError):
        ds.stock_units("D999", "P001")


def test_stock_label_is_consistent_with_units(ds):
    # verified rule: Out of stock = 0, Low stock = 1..15, Available >= 16
    assert ds.quality_report()["status_unit_mismatches"] == []


def test_snapshot_date_and_staleness(ds):
    assert ds.snapshot_date == date(2026, 11, 20)
    assert ds.snapshot_age_days(today=date(2026, 12, 9)) == 19
    assert ds.is_snapshot_stale(today=date(2026, 12, 9), max_age_days=2) is True
    assert ds.is_snapshot_stale(today=date(2026, 11, 21), max_age_days=2) is False


# ---- history ---------------------------------------------------------------
def test_each_retailer_has_ten_history_rows(ds):
    assert len(ds.history_for("R001")) == 10
    assert all(len(ds.history_for(r)) == 10 for r in ds.retailers)


def test_history_row_quantities_are_positive_ints(ds):
    row = ds.history_for("R001")[0]
    assert isinstance(row.last_order_qty, int) and row.last_order_qty > 0


def test_history_for_unknown_retailer_is_empty(ds):
    assert ds.history_for("R999") == []


# ---- preferences -----------------------------------------------------------
def test_calling_window_parses_and_matches(ds):
    pref = ds.preferences["R001"]
    assert pref.window_start == time(15, 0) and pref.window_end == time(17, 0)
    assert pref.in_window(time(15, 0)) is True
    assert pref.in_window(time(16, 59)) is True
    assert pref.in_window(time(17, 0)) is False  # end exclusive
    assert pref.in_window(time(9, 0)) is False


def test_preferred_brands_are_a_tuple_of_catalogue_brands(ds):
    brands = {p.brand for p in ds.products.values()}
    pref = ds.preferences["R001"]
    assert pref.brands == ("Set Wet", "Nihar", "Saffola")
    assert set(pref.brands) <= brands


def test_master_and_preference_languages_agree(ds):
    assert ds.quality_report()["language_mismatches"] == []


# ---- scenarios -------------------------------------------------------------
def test_scenarios_are_loaded_by_id(ds):
    s = ds.scenarios["CS07"]
    assert s.name == "Box versus piece"
    assert "do not guess" in s.expected_behaviour.lower()


# ---- quality report --------------------------------------------------------
def test_quality_report_flags_known_gaps(ds):
    q = ds.quality_report()
    assert q["scenarios_loaded"] == 19
    assert q["inventory_rows"] == 200
    assert q["retailers_without_history"] == []
    assert q["history_orphan_skus"] == []


# ---- validation (bad input must fail loudly, not silently) -----------------
def _copy_with(workbook_path, tmp_path, mutate):
    wb = openpyxl.load_workbook(workbook_path)
    mutate(wb)
    out = tmp_path / "bad.xlsx"
    wb.save(out)
    return out


def test_missing_sheet_raises_data_error(workbook_path, tmp_path):
    bad = _copy_with(workbook_path, tmp_path, lambda wb: wb.remove(wb["Product_Master"]))
    with pytest.raises(DataError, match="Product_Master"):
        load_dataset(bad)


def test_negative_stock_raises_data_error(workbook_path, tmp_path):
    def mutate(wb):
        wb["Distributor_Inventory"]["C2"] = -5

    with pytest.raises(DataError, match="negative"):
        load_dataset(_copy_with(workbook_path, tmp_path, mutate))


def test_stock_for_unknown_sku_raises_data_error(workbook_path, tmp_path):
    def mutate(wb):
        wb["Distributor_Inventory"]["B2"] = "P999"

    with pytest.raises(DataError, match="P999"):
        load_dataset(_copy_with(workbook_path, tmp_path, mutate))


def test_missing_file_raises_data_error(tmp_path):
    with pytest.raises(DataError, match="not found"):
        load_dataset(tmp_path / "nope.xlsx")
