"""Unit and invariant tests for the ICP Analytics pipeline."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ICP_DIR = Path(__file__).resolve().parents[1] / "ICP"
if str(ICP_DIR) not in sys.path:
    sys.path.insert(0, str(ICP_DIR))

import config  # noqa: E402
from icp_pipeline import step1_load, step3_cohorts, step5_models_lookalikes, step6_outputs  # noqa: E402


def _make_eng(rows: list[tuple[str, str, str | None]]) -> pd.DataFrame:
    """Build minimal cleaned engagement DataFrame: (shortcode, start, end)."""
    recs = []
    for i, (sc, st, en) in enumerate(rows):
        recs.append({
            "engagement_id": f"E-{i}",
            "csid": f"CS-{i}",
            "shortcode": sc,
            "client_name_eng": f"Client {sc}",
            "status": "engage" if en is None else "disengage",
            "category": "Engaged",
            "start": pd.Timestamp(st),
            "end": pd.Timestamp(en) if en else pd.NaT,
            "is_active": en is None,
            "role_group": "Accounting",
            "jp_title_base": "Accountant",
            "top_division": "Finance",
        })
    return pd.DataFrame(recs)


def test_timeline_and_30d_milestone_hold_filters_short_spike():
    as_of = pd.Timestamp("2025-12-31")
    # Client A: starts with 2 seats, spikes to 5 seats for only 15 days (replacement overlap), never sustains 5+
    # Client B: starts with 2 seats, reaches 5 seats on 2023-06-01 and holds for 45 days -> confirmed!
    eng = _make_eng([
        ("A", "2023-01-01", None),
        ("A", "2023-01-01", None),
        ("A", "2023-06-01", "2023-06-16"),
        ("A", "2023-06-01", "2023-06-16"),
        ("A", "2023-06-01", "2023-06-16"),
        ("B", "2023-01-01", None),
        ("B", "2023-01-01", None),
        ("B", "2023-06-01", "2023-07-20"),
        ("B", "2023-06-01", "2023-07-20"),
        ("B", "2023-06-01", "2023-07-20"),
    ])
    tl = step3_cohorts.build_timeline(eng, as_of, log=lambda *a: None)
    assert (tl["active_staff"] >= 0).all()

    runs = step3_cohorts.held_run_starts(tl, n=5, hold_days=30, as_of=as_of)
    assert "A" not in set(runs["shortcode"])
    assert "B" in set(runs["shortcode"])
    assert runs.loc[runs["shortcode"] == "B", "run_start"].iloc[0] == pd.Timestamp("2023-06-01")


def test_60d_entry_hold_and_right_censoring():
    as_of = pd.Timestamp("2025-12-31")
    # C1: holds 2 seats for first 60d (2023-01-01..2023-03-02), reaches 5+ on 2023-09-01 -> eligible for 6/12/18/24m, hits in 12m
    # C2: starts with 2 seats, spikes to 4 seats on day 45 -> EXCLUDED from 1-3 cohort!
    # C3: holds 1 seat for 60d starting 2025-07-01 -> t0 = 2025-08-30 -> obs_days = 123 < 183+30 -> NOT eligible for 6m (censored!)
    eng = _make_eng([
        ("C1", "2023-01-01", None),
        ("C1", "2023-01-01", None),
        ("C1", "2023-10-01", None),
        ("C1", "2023-10-01", None),
        ("C1", "2023-10-01", None),
        ("C2", "2023-01-01", None),
        ("C2", "2023-01-01", None),
        ("C2", "2023-02-15", "2023-02-25"),
        ("C2", "2023-02-15", "2023-02-25"),
        ("C3", "2025-07-01", None),
    ])
    ms = pd.DataFrame({
        "shortcode": ["C1", "C2", "C3"],
        "client_name": ["Client 1", "Client 2", "Client 3"],
        "crm_company_id": ["1", "2", "3"],
        "active_flag": ["Yes", "Yes", "Yes"],
        "industry_group": ["Accounting", "Accounting", "Real Estate"],
        "industry_sector": ["Financial & Professional Services", "Financial & Professional Services", "Property & Construction"],
        "industry_source": ["MyStaff Industry Hubspot"] * 3,
        "region": ["AU-NSW", "US", "AU-VIC"],
        "country": ["Australia", "United States", "Australia"],
        "macro_region": ["APAC", "AMER/EMEA", "APAC"],
        "custom_division": ["APAC", "AMER", "AURE"],
        "mystaff_total_staff": [5, 2, 1],
    })
    tl = step3_cohorts.build_timeline(eng, as_of, log=lambda *a: None)
    churn = step3_cohorts.build_churn_spells(tl, as_of)
    master, eng_w, de = step3_cohorts.build_client_master(eng, tl, ms, pd.DataFrame(), as_of, log=lambda *a: None)
    c13 = step3_cohorts.build_cohort_1_3(master, tl, eng_w, de, churn, as_of, log=lambda *a: None)

    assert "C1" in set(c13["shortcode"])
    assert "C2" not in set(c13["shortcode"]), "Client spiking to 4 seats on day 45 must not qualify for 1-3 60d hold"
    assert "C3" in set(c13["shortcode"])

    r1 = c13[c13["shortcode"] == "C1"].iloc[0]
    assert r1["elig_6m"] == 1 and r1["y_5_6m"] == 0.0
    assert r1["elig_12m"] == 1 and r1["y_5_12m"] == 1.0

    r3 = c13[c13["shortcode"] == "C3"].iloc[0]
    assert r3["elig_6m"] == 0 and pd.isna(r3["y_5_6m"]), "Young client must be right-censored out of 6m denominator"


def test_5_9_entry_hold_requires_60_consecutive_days():
    as_of = pd.Timestamp("2025-12-31")
    # Client D holds 5 seats for only 40 days then drops to 4 -> must NOT qualify
    # Client E holds 6 seats for 90 days -> qualifies at spell_start + 60d
    eng = _make_eng(
        [("D", "2023-01-01", None)] * 4
        + [("D", "2023-01-01", "2023-02-10")]
        + [("E", "2023-01-01", None)] * 6
    )
    tl = step3_cohorts.build_timeline(eng, as_of, log=lambda *a: None)
    sp = step3_cohorts.held_band_spells(tl, lo=5, hi=9, hold_days=60, as_of=as_of)
    assert "D" not in set(sp["shortcode"])
    assert "E" in set(sp["shortcode"])
    assert sp.loc[sp["shortcode"] == "E", "qual_date"].iloc[0] == pd.Timestamp("2023-03-02")


def test_industry_alignment_guard_detects_corrupted_and_accepts_clean():
    bad_df = pd.DataFrame({
        "Shortcode": [f"S{i}" for i in range(9)],
        "Client": [
            "Alpha Accounting", "Beta Tax CPA", "Gamma Bookkeeping",
            "Delta Realty", "Echo Real Estate", "Foxtrot Property",
            "Golf Law", "Hotel Legal", "India Solicitors",
        ],
        "Industry Hubspot": ["Restaurants"] * 9,
        "Industry Roll Up": ["Food"] * 9,
    })
    good_df = bad_df.copy()
    good_df["Industry Hubspot"] = [
        "Accounting", "Accounting", "Accounting",
        "Real Estate", "Real Estate", "Real Estate",
        "Law Practice", "Legal Services", "Legal Services",
    ]
    assert not step1_load.check_industry_alignment(bad_df)["passed"]
    assert step1_load.check_industry_alignment(good_df)["passed"]

    ms, audit = step1_load.format_mystaff(bad_df, raw_industry_fallback=good_df, log=lambda *a: None)
    assert audit["industry_source_used"] == "fallback_10052026"
    assert (ms["Industry Hubspot"] == good_df["Industry Hubspot"]).all()


def test_min_positives_hard_gate_skips_rare_events():
    df = pd.DataFrame({
        "shortcode": [f"C{i}" for i in range(50)],
        "y_rare": [1] * 8 + [0] * 42,
        "seats_d60": [1, 2] * 25,
        "n_depts_cur": [1] * 50,
        "added_seat_in_60d": [0] * 50,
        "early_leaver_in_60d": [0] * 50,
        "industry_fit": ["Accounting"] * 50,
        "country": ["Australia"] * 50,
        "custom_division_grp": ["APAC"] * 50,
        "start_jp_category_grp": ["Accounting"] * 50,
        "start_top_division": ["Finance"] * 50,
    })
    res = step5_models_lookalikes.fit_propensity_model(
        df,
        step5_models_lookalikes.C13_NUM,
        step5_models_lookalikes.C13_CAT,
        "y_rare",
        "rare test",
        log=lambda *a: None,
    )
    assert res["fitted"] is False
    assert "Descriptive only" in res["summary"]["status"]


def test_gower_lookalike_bounds_missing_safe_and_no_self_match():
    winners = pd.DataFrame([
        {
            "shortcode": "W1", "client_name": "Winner One", "months_to_5": 8.0,
            "industry_group": "Real Estate", "industry_sector": "Property & Construction",
            "custom_division": "AURE", "country": "Australia",
            "start_jp_category": "Real Estate", "start_top_division": "Property",
            "seats_band_num": 2.0, "n_depts_cur": 1,
            "emp_band": "51-200", "emp_band_ord": 3.0, "revenue_band": "$10M-25M", "revenue_band_ord": 4.0,
        },
        {
            "shortcode": "W2", "client_name": "Winner Two", "months_to_5": 11.0,
            "industry_group": "Technology", "industry_sector": "Technology & Media",
            "custom_division": "USIT", "country": "United States",
            "start_jp_category": "IT Software Development", "start_top_division": "Tech",
            "seats_band_num": 3.0, "n_depts_cur": 2,
            "emp_band": "Unknown", "emp_band_ord": np.nan, "revenue_band": "Unknown", "revenue_band_ord": np.nan,
        },
    ])
    candidates = pd.DataFrame([
        # Exact match to W1 on Core traits, but missing Size -> should still score 100 vs W1 (not penalized!)
        {
            "shortcode": "ACT1", "client_name": "Active RE",
            "industry_group": "Real Estate", "industry_sector": "Property & Construction",
            "custom_division": "AURE", "country": "Australia",
            "start_jp_category": "Real Estate", "start_top_division": "Property",
            "seats_band_num": 2.0, "n_depts_cur": 1,
            "emp_band": "Unknown", "emp_band_ord": np.nan, "revenue_band": "Unknown", "revenue_band_ord": np.nan,
        },
        # Same shortcode as W1 -> must exclude self-match!
        {
            "shortcode": "W1", "client_name": "Winner One",
            "industry_group": "Real Estate", "industry_sector": "Property & Construction",
            "custom_division": "AURE", "country": "Australia",
            "start_jp_category": "Real Estate", "start_top_division": "Property",
            "seats_band_num": 2.0, "n_depts_cur": 1,
            "emp_band": "51-200", "emp_band_ord": 3.0, "revenue_band": "$10M-25M", "revenue_band_ord": 4.0,
        },
    ])
    res = step5_models_lookalikes.compute_gower_lookalikes(
        candidates, winners, config.LOOKALIKE_WEIGHTS_1_3, "months_to_5", "lk", top_k=1, log=lambda *a: None
    )
    assert res.loc[0, "lk_score"] == 100.0
    assert "W1" in res.loc[0, "lk_top3_twins"]
    assert "W1" not in res.loc[1, "lk_top3_twins"], "Self-match must be excluded"
    assert 0.0 <= res.loc[1, "lk_score"] <= 100.0


def test_json_safe_rejects_nan_and_inf():
    raw = {"a": np.nan, "b": float("inf"), "c": pd.Timestamp("2026-12-09"), "d": np.int64(42)}
    clean = step6_outputs._json_safe(raw)
    dumped = json.dumps(clean, allow_nan=False)
    parsed = json.loads(dumped)
    assert parsed == {"a": None, "b": None, "c": "2026-12-09", "d": 42}


def test_audit_regressions_zero_day_zero_dip_and_size_no_clip():
    as_of = pd.Timestamp("2025-12-31")
    # 1. Zero-day start==end placement dropped by clean_engagement
    raw_eng = pd.DataFrame([
        {
            "Engagement ID": "E1", "CSID": "CS1", "Shortcode": "GOOD", "Client Name": "Good Co",
            "Engagement Status": "engage", "Category": "Engaged",
            "Engagement Date": "2023-01-01", "Disengagement Date": None,
        },
        {
            "Engagement ID": "E2", "CSID": "CS2", "Shortcode": "GOOD", "Client Name": "Good Co",
            "Engagement Status": "disengage", "Category": "Engaged",
            "Engagement Date": "2023-01-05", "Disengagement Date": "2023-01-05",
        },
    ])
    ms_min = pd.DataFrame({"shortcode": ["GOOD"], "internal_flag": [False]})
    cleaned, _ = step1_load.clean_engagement(raw_eng, ms_min, as_of, log=lambda *a: None)
    assert len(cleaned) == 1, "Zero-day placement (start == end) must be dropped"

    # 2. Cohort 1-3 client dipping to 0 between day 30 and day 60 must be excluded
    eng_dip = _make_eng([
        ("DIP", "2023-01-01", "2023-02-10"),   # active at d30 (Jan 31), exits day 40 -> 0 seats!
        ("DIP", "2023-02-25", None),           # returns before d60 (Mar 2) -> active at d60
    ])
    # 3. Company size: peak_seats >= employees_parsed must become Unknown (not clipped to 1-10),
    #    while 'onshore ... excluding Cloudstaff' must keep parsed count!
    eng_sz = _make_eng([("BIG", "2023-01-01", None)] * 66 + [("ONSH", "2023-01-01", None)] * 20)
    eng_all = pd.concat([eng_dip, eng_sz], ignore_index=True)
    ms = pd.DataFrame({
        "shortcode": ["DIP", "BIG", "ONSH"],
        "client_name": ["Dip Co", "Big Co", "Onshore Co"],
        "crm_company_id": ["1", "2", "3"],
        "active_flag": ["Yes", "Yes", "Yes"],
        "industry_group": ["Technology"] * 3,
        "industry_sector": ["Technology & Media"] * 3,
        "industry_source": ["MyStaff Industry Hubspot"] * 3,
        "region": ["US"] * 3,
        "country": ["United States"] * 3,
        "macro_region": ["AMER/EMEA"] * 3,
        "custom_division": ["USIT"] * 3,
        "mystaff_total_staff": [1, 66, 20],
    })
    go = pd.DataFrame([
        {
            "shortcode": "BIG", "employees_raw": "~60 employees (LinkedIn)", "employees_parsed": 60.0,
            "revenue_band": "$10M-25M", "revenue_band_order": 4.0, "strategic_tier_clean": "Mid-Market",
        },
        {
            "shortcode": "ONSH", "employees_raw": "80 onshore employees (excluding Cloudstaff)", "employees_parsed": 80.0,
            "revenue_band": "$10M-25M", "revenue_band_order": 4.0, "strategic_tier_clean": "Mid-Market",
        },
    ])
    tl = step3_cohorts.build_timeline(eng_all, as_of, log=lambda *a: None)
    churn = step3_cohorts.build_churn_spells(tl, as_of)
    master, eng_w, de = step3_cohorts.build_client_master(eng_all, tl, ms, go, as_of, log=lambda *a: None)
    c13 = step3_cohorts.build_cohort_1_3(master, tl, eng_w, de, churn, as_of, log=lambda *a: None)

    assert "DIP" not in set(c13["shortcode"]), "Client dipping to 0 between d30 & d60 must not qualify"
    m_big = master[master["shortcode"] == "BIG"].iloc[0]
    m_onsh = master[master["shortcode"] == "ONSH"].iloc[0]
    assert m_big["emp_band"] == "Unknown", "peak_seats >= employees_parsed must not clip to 1-10"
    assert m_onsh["emp_band"] == "51-200", "Onshore count mentioning 'excluding Cloudstaff' must be preserved"


class TestICPPipeline(unittest.TestCase):
    def test_01_timeline_30d_hold(self):
        test_timeline_and_30d_milestone_hold_filters_short_spike()

    def test_02_60d_entry_and_censoring(self):
        test_60d_entry_hold_and_right_censoring()

    def test_03_5_9_entry_hold(self):
        test_5_9_entry_hold_requires_60_consecutive_days()

    def test_04_industry_alignment_guard(self):
        test_industry_alignment_guard_detects_corrupted_and_accepts_clean()

    def test_05_min_positives_hard_gate(self):
        test_min_positives_hard_gate_skips_rare_events()

    def test_06_gower_lookalike_invariants(self):
        test_gower_lookalike_bounds_missing_safe_and_no_self_match()

    def test_07_json_safe(self):
        test_json_safe_rejects_nan_and_inf()

    def test_08_audit_regressions(self):
        test_audit_regressions_zero_day_zero_dip_and_size_no_clip()


if __name__ == "__main__":
    unittest.main()
