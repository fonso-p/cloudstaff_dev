"""Step 4: Conversion matrices (6/12/18/24m), two-layer ICP profiles (Core + Size-scoped), and winner rosters.

Statistical honesty rules (aligned with cs-dashboard):
  - Exact Wilson 95% confidence intervals on all conversion rates.
  - Two-sided Fisher exact / chi-square p-values comparing each trait level vs the rest of the cohort.
  - Groups with n < MIN_GROUP_TEST (20) are flagged small_group=True and left out of significance claims.
  - Enriched Size Layer (Employees / Revenue / Strategic Tier) is profiled STRICTLY within clients with
    researched size (has_size == True) so unresearched churned clients never introduce survivorship bias.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency, fisher_exact
from lifelines import KaplanMeierFitter

import config


# ================================================================ Statistical helpers
def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score 95% confidence interval for a binomial proportion k / n."""
    if n <= 0:
        return np.nan, np.nan
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)


def two_by_two_pvalue(k_in: int, n_in: int, k_tot: int, n_tot: int) -> float:
    """Two-sided p-value comparing group (k_in/n_in) against rest of cohort."""
    n_out = n_tot - n_in
    k_out = k_tot - k_in
    if n_in < config.MIN_GROUP_TEST or n_out < config.MIN_GROUP_TEST:
        return np.nan
    table = np.array([[k_in, n_in - k_in], [k_out, n_out - k_out]], dtype=int)
    if (table < 0).any() or table.sum() == 0:
        return np.nan
    # Use Fisher exact when any expected cell is small; chi-square otherwise
    row_sums = table.sum(axis=1, keepdims=True)
    col_sums = table.sum(axis=0, keepdims=True)
    expected = row_sums * col_sums / table.sum()
    if (expected < 5).any():
        _, p = fisher_exact(table, alternative="two-sided")
        return float(p)
    _, p, _, _ = chi2_contingency(table, correction=True)
    return float(p)


# ================================================================ Conversion Matrix
def build_conversion_matrix(
    cohort_1_3: pd.DataFrame,
    cohort_5_9_clients: pd.DataFrame,
    log=print,
) -> pd.DataFrame:
    """Conversion rates across 6/12/18/24m for all 3 cohorts x Global / APAC / AMER-EMEA."""
    specs = [
        ("1-3 -> 5+", cohort_1_3, 5),
        ("1-3 -> 20+", cohort_1_3, 20),
        ("5-9 -> 20+", cohort_5_9_clients, 20),
    ]
    cuts = [
        ("Global", None),
        ("APAC", "APAC"),
        ("AMER/EMEA", "AMER/EMEA"),
    ]
    rows = []
    for cohort_label, df, target in specs:
        m_col = f"months_to_{target}"
        for reg_label, reg_val in cuts:
            sub_reg = df if reg_val is None else df[df["macro_region"] == reg_val]
            for h in config.HORIZONS_MONTHS:
                y_col = f"y_{target}_{h}m"
                c_col = f"churn_{h}m"
                elig = sub_reg[sub_reg[y_col].notna()]
                n = int(len(elig))
                k = int(elig[y_col].sum()) if n else 0
                rate = k / n if n else np.nan
                lo, hi = wilson_ci(k, n)
                winners = elig[elig[y_col] == 1]
                med_m = float(winners[m_col].median()) if len(winners) else np.nan
                churn_rate = float(elig[c_col].mean()) if n and c_col in elig.columns else np.nan
                rows.append({
                    "cohort": cohort_label,
                    "region_cut": reg_label,
                    "horizon_months": h,
                    "eligible_clients": n,
                    "winners": k,
                    "conversion_rate": round(rate, 4) if pd.notna(rate) else np.nan,
                    "ci_95_low": lo,
                    "ci_95_high": hi,
                    "median_months_to_hit": round(med_m, 1) if pd.notna(med_m) else np.nan,
                    "churn_rate_in_horizon": round(churn_rate, 4) if pd.notna(churn_rate) else np.nan,
                    "modeling_status": "Modelled (>=15)" if k >= config.MIN_POSITIVES_FOR_MODEL else "Descriptive only (<15)",
                })
    out = pd.DataFrame(rows)
    g12 = out[(out["region_cut"] == "Global") & (out["horizon_months"] == 24)]
    summary_str = " | ".join(
        f"{r.cohort}: {r.winners}/{r.eligible_clients} ({r.conversion_rate:.1%})"
        for r in g12.itertuples()
    )
    log(f"[4 profiles] Global 24m conversion rates: {summary_str}")
    return out


# ================================================================ Univariate ICP Profiling
def _add_profile_bins(df: pd.DataFrame, cohort_type: str) -> pd.DataFrame:
    """Create clean human-readable categorical buckets for numeric early signals."""
    d = df.copy()
    if cohort_type == "1-3":
        d["starting_seats_band"] = d["seats_d60"].astype(int).astype(str) + " seat(s)"
        d["multi_dept_flag"] = np.where(d["n_depts_cur"] >= 2, "2+ departments", "1 department")
        d["added_seat_60d_flag"] = np.where(d["added_seat_in_60d"] == 1, "Added seat(s) in d31-60", "Flat in d31-60")
        d["early_leaver_60d_flag"] = np.where(d["early_leaver_in_60d"] == 1, "Had early exit (d0-60)", "No early exit")
    else:
        d["starting_seats_band"] = pd.cut(
            d["seats_at_t0"], bins=[4, 5, 6, 7, 9], labels=["5 seats", "6 seats", "7 seats", "8-9 seats"]
        ).astype(str)
        d["multi_dept_flag"] = pd.cut(
            d["n_depts_cur"], bins=[-1, 1, 2, 4, 100], labels=["1 dept", "2 depts", "3-4 depts", "5+ depts"]
        ).astype(str)
        d["hires_180d_band"] = pd.cut(
            d["hires_180d"], bins=[-1, 0, 2, 5, 1000], labels=["0 hires", "1-2 hires", "3-5 hires", "6+ hires"]
        ).astype(str)
        d["seat_change_180d_band"] = pd.cut(
            d["seat_change_180d"], bins=[-1000, -1, 0, 2, 1000], labels=["Shrunk (<0)", "Flat (0)", "Grew (+1-2)", "Fast (+3+)"]
        ).astype(str)

    # Top-15 JP Title Base + Other/Unknown so the title profile stays readable
    if "start_jp_title_base" in d.columns:
        top_t = list(d.loc[d["start_jp_title_base"] != "Unknown", "start_jp_title_base"].value_counts().index[:15])
        d["start_jp_title_grp"] = np.where(
            d["start_jp_title_base"].eq("Unknown"),
            "Unknown",
            np.where(d["start_jp_title_base"].isin(top_t), d["start_jp_title_base"], "Other"),
        )
    return d


def _profile_traits(
    df: pd.DataFrame,
    cohort_label: str,
    target: int,
    horizons: tuple[int, ...],
    traits: list[tuple[str, str]],
    region_cuts: list[tuple[str, str | None]],
    layer_name: str,
    full_base_rates: dict[tuple[str, int], float] | None = None,
) -> pd.DataFrame:
    rows = []
    for reg_label, reg_val in region_cuts:
        sub_reg = df if reg_val is None else df[df["macro_region"] == reg_val]
        for h in horizons:
            y_col = f"y_{target}_{h}m"
            elig = sub_reg[sub_reg[y_col].notna()]
            n_tot = int(len(elig))
            k_tot = int(elig[y_col].sum()) if n_tot else 0
            base_rate = k_tot / n_tot if n_tot else np.nan
            full_rate = full_base_rates.get((reg_label, h), base_rate) if full_base_rates else base_rate
            if n_tot == 0:
                continue
            for col, label in traits:
                if col not in elig.columns:
                    continue
                # For Size Layer traits, evaluate strictly among rows where THIS specific field is known
                # (avoids confounding 'includes Cloudstaff' excluded rows as 'Unknown').
                t_elig = elig[elig[col].astype(str) != "Unknown"] if layer_name.startswith("Size") else elig
                t_n_tot = int(len(t_elig))
                t_k_tot = int(t_elig[y_col].sum()) if t_n_tot else 0
                t_base = t_k_tot / t_n_tot if t_n_tot else np.nan
                if t_n_tot == 0:
                    continue
                grp = t_elig.groupby(col, observed=False)[y_col].agg(n="size", k="sum").reset_index()
                for r in grp.itertuples():
                    n_g = int(r.n)
                    k_g = int(r.k)
                    if n_g == 0:
                        continue
                    rate = k_g / n_g
                    lo, hi = wilson_ci(k_g, n_g)
                    lift = (rate / t_base) if (pd.notna(t_base) and t_base > 0) else np.nan
                    pval = two_by_two_pvalue(k_g, n_g, t_k_tot, t_n_tot)
                    rows.append({
                        "layer": layer_name,
                        "cohort": cohort_label,
                        "region_cut": reg_label,
                        "horizon_months": h,
                        "trait": label,
                        "level": str(getattr(r, col)),
                        "n_eligible": n_g,
                        "n_winners": k_g,
                        "conversion_rate": round(rate, 4),
                        "ci_95_low": lo,
                        "ci_95_high": hi,
                        "cohort_base_rate": round(t_base, 4),
                        "full_cohort_base_rate": round(full_rate, 4) if pd.notna(full_rate) else np.nan,
                        "lift_vs_avg": round(lift, 2) if pd.notna(lift) else np.nan,
                        "p_value": round(pval, 4) if pd.notna(pval) else np.nan,
                        "small_group_lt20": bool(n_g < config.MIN_GROUP_TEST),
                        "rankable_ge30": bool(n_g >= config.MIN_GROUP_RANK),
                    })
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(
            ["cohort", "region_cut", "horizon_months", "trait", "rankable_ge30", "lift_vs_avg", "n_eligible"],
            ascending=[True, True, True, True, False, False, False],
        ).reset_index(drop=True)
    return out


def build_icp_profiles(
    cohort_1_3: pd.DataFrame,
    cohort_5_9_clients: pd.DataFrame,
    log=print,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build Core Layer ICP profile (100% coverage) and Enriched Size Layer ICP profile (researched subset only)."""
    c13 = _add_profile_bins(cohort_1_3, "1-3")
    c59 = _add_profile_bins(cohort_5_9_clients, "5-9")

    core_traits_13 = [
        ("industry_group", "Industry Group"),
        ("industry_sector", "Industry Sector"),
        ("country", "Country"),
        ("macro_region", "Macro Region"),
        ("custom_division", "Custom Division (HubSpot)"),
        ("start_jp_category", "Starting JP Category"),
        ("start_jp_title_grp", "Starting JP Title Base"),
        ("start_top_division", "Top Division"),
        ("starting_seats_band", "Starting Seats (Day 60)"),
        ("multi_dept_flag", "Departments at Day 60"),
        ("added_seat_60d_flag", "Added Seat in Days 31-60"),
        ("early_leaver_60d_flag", "Early Exit in Days 0-60"),
    ]
    core_traits_59 = [
        ("industry_group", "Industry Group"),
        ("industry_sector", "Industry Sector"),
        ("country", "Country"),
        ("macro_region", "Macro Region"),
        ("custom_division", "Custom Division (HubSpot)"),
        ("start_jp_category", "Starting JP Category"),
        ("dominant_jp_category_cur", "Dominant JP Category at 5-9"),
        ("start_top_division", "Top Division"),
        ("starting_seats_band", "Seats at 5-9 Entry"),
        ("multi_dept_flag", "Departments at 5-9 Entry"),
        ("hires_180d_band", "Hires in Prior 180d"),
        ("seat_change_180d_band", "Net Seat Change Prior 180d"),
    ]
    size_traits = [
        ("emp_band", "Company Size (Employees, ex-CS)"),
        ("revenue_band", "Annual Revenue (USD)"),
        ("strategic_tier_clean", "Strategic Tier (Researched)"),
    ]
    region_cuts = [("Global", None), ("APAC", "APAC"), ("AMER/EMEA", "AMER/EMEA")]

    # Core Layer tables
    core_frames = [
        _profile_traits(c13, "1-3 -> 5+", 5, (12, 24), core_traits_13, region_cuts, "Core"),
        _profile_traits(c13, "1-3 -> 20+", 20, (24,), core_traits_13, [("Global", None)], "Core"),
        _profile_traits(c59, "5-9 -> 20+", 20, (12, 24), core_traits_59, region_cuts, "Core"),
    ]
    profile_core = pd.concat([f for f in core_frames if not f.empty], ignore_index=True)

    # Enriched Size Layer: STRICTLY within researched clients (has_size == True) to avoid survivorship bias
    def _full_rates(df, target, horizons):
        res = {}
        for reg_label, reg_val in region_cuts:
            sr = df if reg_val is None else df[df["macro_region"] == reg_val]
            for h in horizons:
                el = sr[sr[f"y_{target}_{h}m"].notna()]
                res[(reg_label, h)] = float(el[f"y_{target}_{h}m"].mean()) if len(el) else np.nan
        return res

    c13_sz = c13[c13["has_size"]].copy()
    c59_sz = c59[c59["has_size"]].copy()
    size_frames = [
        _profile_traits(c13_sz, "1-3 -> 5+", 5, (12, 24), size_traits, region_cuts, "Size (Researched Subset)", _full_rates(c13, 5, (12, 24))),
        _profile_traits(c13_sz, "1-3 -> 20+", 20, (24,), size_traits, [("Global", None)], "Size (Researched Subset)", _full_rates(c13, 20, (24,))),
        _profile_traits(c59_sz, "5-9 -> 20+", 20, (12, 24), size_traits, region_cuts, "Size (Researched Subset)", _full_rates(c59, 20, (12, 24))),
    ]
    profile_size = pd.concat([f for f in size_frames if not f.empty], ignore_index=True)

    log(
        f"[4 profiles] ICP profiles built: Core={len(profile_core):,} rows | "
        f"Size (researched subset)={len(profile_size):,} rows "
        f"(1-3 researched={len(c13_sz)}/{len(c13)}, 5-9 researched={len(c59_sz)}/{len(c59)})"
    )
    return profile_core, profile_size


# ================================================================ Named Winner Rosters
def build_winner_rosters(
    cohort_1_3: pd.DataFrame,
    cohort_5_9_clients: pd.DataFrame,
    log=print,
) -> dict[str, pd.DataFrame]:
    """Named historical rosters for all 3 cohorts (written strictly to OneDrive Excel, never git)."""
    def _extract(df: pd.DataFrame, target: int, cohort_name: str, include_ever_post24: bool = False) -> pd.DataFrame:
        m_col = f"months_to_{target}"
        hit_dt_col = f"hit_{target}_date"
        # Confirmed winners within 24m (regardless of whether full 24m elapsed yet, since they ALREADY hit & held 30d within 24m!)
        # We also flag whether they were in the strictly uncensored 24m denominator (`in_24m_uncensored_denom`).
        d = df.copy()
        d["reached_within_6m"] = d[m_col].notna() & (d[m_col] <= 6.0)
        d["reached_within_12m"] = d[m_col].notna() & (d[m_col] <= 12.0)
        d["reached_within_18m"] = d[m_col].notna() & (d[m_col] <= 18.0)
        d["reached_within_24m"] = d[m_col].notna() & (d[m_col] <= 24.0)
        d["in_24m_uncensored_denom"] = d["elig_24m"].astype(bool)

        if include_ever_post24:
            sub = d[d[m_col].notna()].copy()
            sub["milestone_window"] = np.where(sub["reached_within_24m"], "Within 24m", "After 24m (Reference)")
        else:
            sub = d[d["reached_within_24m"]].copy()
            sub["milestone_window"] = "Within 24m"

        keep = [
            "shortcode",
            "client_name",
            "crm_company_id",
            "milestone_window",
            "start_date",
            "t0",
            hit_dt_col,
            m_col,
            "reached_within_6m",
            "reached_within_12m",
            "reached_within_18m",
            "reached_within_24m",
            "in_24m_uncensored_denom",
            "seats_band_num",
            "peak_seats",
            "current_seats",
            "macro_region",
            "country",
            "region",
            "custom_division",
            "industry_group",
            "industry_sector",
            "start_jp_category",
            "start_jp_title_base",
            "start_top_division",
            "n_depts_cur",
            "emp_band",
            "employees_adj",
            "revenue_band",
            "strategic_tier_clean",
        ]
        cols = [c for c in keep if c in sub.columns]
        out = sub[cols].rename(columns={
            "t0": "anchor_date_post_60d",
            "seats_band_num": "seats_at_anchor",
        }).sort_values([m_col, "peak_seats"], ascending=[True, False]).reset_index(drop=True)
        return out

    w_13_5 = _extract(cohort_1_3, 5, "1-3 -> 5+", include_ever_post24=False)
    w_13_20 = _extract(cohort_1_3, 20, "1-3 -> 20+", include_ever_post24=True)
    w_59_20 = _extract(cohort_5_9_clients, 20, "5-9 -> 20+", include_ever_post24=False)

    log(
        f"[4 profiles] winner rosters: 1-3->5+ (<=24m): {len(w_13_5)} | "
        f"1-3->20+ (<=24m: {int(w_13_20['reached_within_24m'].sum())}, total ever: {len(w_13_20)}) | "
        f"5-9->20+ (<=24m): {len(w_59_20)}"
    )
    return {
        "winners_1_3_to_5": w_13_5,
        "winners_1_3_to_20": w_13_20,
        "winners_5_9_to_20": w_59_20,
    }


# ================================================================ Kaplan-Meier Segment Summary (SC_disengagement style)
def _km_estimates(df: pd.DataFrame, dur_col: str, ev_col: str, horizon_months: tuple[int, ...], cumulative: bool, min_at_risk: int = 15) -> dict:
    d = df[df[dur_col].notna() & (df[dur_col] >= 0)]
    out = {}
    if d.empty:
        for h in horizon_months:
            out[h] = (np.nan, np.nan, np.nan)
        return out
    kmf = KaplanMeierFitter().fit(d[dur_col], event_observed=d[ev_col])
    ci = kmf.confidence_interval_survival_function_
    for h in horizon_months:
        t = config.horizon_days(h)
        # Require at least min_at_risk clients observed at least t days (or still in the race at t)
        if int((d["obs_days_after_t0"] >= t).sum()) < min_at_risk:
            out[h] = (np.nan, np.nan, np.nan)
            continue
        s = float(kmf.survival_function_at_times(t).iloc[0])
        row = ci.asof(t)
        s_lo, s_hi = float(row.iloc[0]), float(row.iloc[1])
        if cumulative:
            out[h] = (round(1.0 - s, 4), round(1.0 - s_hi, 4), round(1.0 - s_lo, 4))
        else:
            out[h] = (round(s, 4), round(s_lo, 4), round(s_hi, 4))
    return out


def build_segment_km_summary(
    cohort_1_3: pd.DataFrame,
    current_1_3: pd.DataFrame,
    log=print,
) -> pd.DataFrame:
    """Kaplan-Meier Segment Summary (mirrors SC_disengagement.ipynb cell 9).

    One row per group (with 'All clients (Baseline)' pinned first per dimension):
      - Clients (2021+), % starting 2-3 seats, n observed >= 24m
      - KM cumulative % reaching 5+ at 6 / 12 / 18 / 24m
      - KM % retained (not churned) at 6 / 12 / 18 / 24m
      - 24m reach 20+ %, median months to 5+, active lookalikes today
    """
    dims = [
        ("industry_group", "Industry Group", 20),
        ("custom_division", "Custom Division (HubSpot)", 20),
        ("start_jp_category", "Starting JP Category", 20),
        ("country", "Country", 20),
        ("start_jp_title_base", "Starting JP Title Base", 15),
    ]
    rows = []

    def _row(dim_label: str, seg_name: str, g: pd.DataFrame, act_n: int, is_base: bool = False) -> dict:
        r5 = _km_estimates(g, "km_5_days", "km_5_event", config.HORIZONS_MONTHS, cumulative=True)
        ret = _km_estimates(g, "km_churn_days", "km_churn_event", config.HORIZONS_MONTHS, cumulative=False)
        elig24 = g[g["y_20_24m"].notna()]
        hit5 = g[g["months_to_5"].notna() & (g["months_to_5"] <= 24.0)]
        rec = {
            "dimension": dim_label,
            "segment": seg_name,
            "is_baseline": bool(is_base),
            "clients_2021plus": int(len(g)),
            "pct_start_2_3": round(float((g["seats_d60"] >= 2).mean()), 4) if len(g) else np.nan,
            "n_observed_24m": int(len(elig24)),
            "reach5_6m": r5[6][0],
            "reach5_12m": r5[12][0],
            "reach5_18m": r5[18][0],
            "reach5_24m": r5[24][0],
            "retained_6m": ret[6][0],
            "retained_12m": ret[12][0],
            "retained_18m": ret[18][0],
            "retained_24m": ret[24][0],
            "reach20_24m": round(float(elig24["y_20_24m"].mean()), 4) if len(elig24) >= 15 else np.nan,
            "median_months_to_5": round(float(hit5["months_to_5"].median()), 1) if len(hit5) else np.nan,
            "active_1_3_now": int(act_n),
        }
        return rec

    for col, dim_label, min_n in dims:
        # Baseline row first
        rows.append(_row(dim_label, "All clients (Baseline)", cohort_1_3, len(current_1_3), is_base=True))
        act_counts = current_1_3[col].value_counts().to_dict() if col in current_1_3.columns else {}
        grp_rows = []
        for seg, g in cohort_1_3.groupby(col, observed=False):
            seg_s = str(seg)
            if seg_s in ("Unknown", "Other/Unknown", "") or len(g) < min_n:
                continue
            grp_rows.append(_row(dim_label, seg_s, g, int(act_counts.get(seg, 0)), is_base=False))
        grp_rows.sort(key=lambda r: (-(r["reach5_24m"] if pd.notna(r["reach5_24m"]) else -1), -r["clients_2021plus"]))
        rows.extend(grp_rows)

    out = pd.DataFrame(rows)
    log(f"[4 profiles] KM segment summary built: {len(out):,} rows across {len(dims)} dimensions")
    return out


# ================================================================ Multi-Feature Combination Discovery
def _prep_combo_cols(df: pd.DataFrame, is_5_9: bool = False) -> pd.DataFrame:
    d = df.copy()
    if is_5_9:
        d["seat_tier"] = np.where(d["seats_at_t0"] >= 8, "8-9 seats", "5-7 seats")
    else:
        d["seat_tier"] = np.where(d["seats_d60"] >= 2, "Started 2-3 seats", "Started 1 seat")
    d["size_grp"] = np.where(
        d["emp_band"].isin(["51-200", "201+"]),
        "51+ employees",
        np.where(d["emp_band"].isin(["1-10", "11-50"]), "1-50 employees", "Unknown"),
    )
    return d


def build_feature_combinations(
    cohort_1_3: pd.DataFrame,
    cohort_5_9_clients: pd.DataFrame,
    current_1_3: pd.DataFrame,
    current_5_9: pd.DataFrame,
    log=print,
) -> pd.DataFrame:
    """Systematically discover 2-feature and 3-feature combinations that strongly indicate growth vs normal."""
    c13 = _prep_combo_cols(cohort_1_3, is_5_9=False)
    act13 = _prep_combo_cols(current_1_3.assign(seats_d60=current_1_3["current_seats"]), is_5_9=False)
    c59 = _prep_combo_cols(cohort_5_9_clients, is_5_9=True)
    act59 = _prep_combo_cols(current_5_9.assign(seats_at_t0=current_5_9["current_seats"]), is_5_9=True)

    # Specs: (cohort_label, hist_df, act_df, target, y24_col, y12_col, m_col, combo_specs)
    combo_specs_13 = [
        # 2-way Core combinations (with & without seat count)
        (("macro_region", "seat_tier"), "Region x Starting Seats", 20, False),
        (("country", "industry_group"), "Industry x Country", 20, False),
        (("macro_region", "industry_group"), "Industry x Region", 20, False),
        (("custom_division", "seat_tier"), "Division x Starting Seats", 20, False),
        (("custom_division", "industry_group"), "Division x Industry", 20, False),
        (("custom_division", "start_jp_category"), "Division x Role", 20, False),
        (("country", "start_jp_category"), "Country x Role", 20, False),
        (("industry_group", "seat_tier"), "Industry x Starting Seats", 20, False),
        (("start_jp_category", "seat_tier"), "Role x Starting Seats", 20, False),
        (("macro_region", "start_jp_category"), "Region x Role", 20, False),
        (("industry_group", "start_jp_category"), "Industry x Role", 20, False),
        (("macro_region", "start_jp_title_base"), "Region x JP Title", 15, False),
        (("start_jp_title_base", "seat_tier"), "JP Title x Starting Seats", 15, False),
        # 2-way Size combinations (benchmarked strictly against researched-client baseline!)
        (("macro_region", "size_grp"), "Region x Company Size*", 20, True),
        (("custom_division", "size_grp"), "Division x Company Size*", 15, True),
        (("seat_tier", "size_grp"), "Starting Seats x Company Size*", 20, True),
        (("industry_group", "size_grp"), "Industry x Company Size*", 15, True),
        (("start_jp_category", "size_grp"), "Role x Company Size*", 15, True),
        # 3-way high-signal combinations (with & without seat count)
        (("macro_region", "industry_group", "seat_tier"), "Region x Industry x Starting Seats", 15, False),
        (("macro_region", "start_jp_category", "seat_tier"), "Region x Role x Starting Seats", 15, False),
        (("macro_region", "seat_tier", "size_grp"), "Region x Starting Seats x Size*", 15, True),
        (("macro_region", "industry_group", "start_jp_category"), "Region x Industry x Role", 15, False),
        (("macro_region", "industry_group", "size_grp"), "Region x Industry x Size*", 15, True),
        (("macro_region", "start_jp_category", "size_grp"), "Region x Role x Size*", 15, True),
    ]
    combo_specs_59 = [
        (("macro_region", "seat_tier"), "Region x 5-9 Seat Band", 15, False),
        (("macro_region", "industry_group"), "Region x Industry", 15, False),
        (("macro_region", "start_jp_category"), "Region x Role", 15, False),
        (("macro_region", "size_grp"), "Region x Company Size*", 15, True),
        (("custom_division", "size_grp"), "Division x Company Size*", 15, True),
        (("industry_group", "start_jp_category"), "Industry x Role", 15, False),
        (("start_jp_category", "size_grp"), "Role x Company Size*", 15, True),
    ]

    all_rows = []
    for cohort_lbl, hist_df, act_df, target, y24_col, y12_col, m_col, specs in [
        ("1-3 -> 5+", c13, act13, 5, "y_5_24m", "y_5_12m", "months_to_5", combo_specs_13),
        ("5-9 -> 20+", c59, act59, 20, "y_20_24m", "y_20_12m", "months_to_20", combo_specs_59),
    ]:
        elig_all = hist_df[hist_df[y24_col].notna()]
        elig_sz = elig_all[elig_all["size_grp"] != "Unknown"]
        elig12_all = hist_df[hist_df[y12_col].notna()]

        for cols, ctype, min_n, is_size in specs:
            pool = elig_sz if is_size else elig_all
            n_tot = int(len(pool))
            k_tot = int(pool[y24_col].sum()) if n_tot else 0
            base_rate = k_tot / n_tot if n_tot else np.nan
            if n_tot == 0 or not base_rate:
                continue

            # Pre-index active lookalikes and 12m rates by exact tuple key
            act_counts = act_df.groupby(list(cols), observed=False).size().to_dict()
            p12 = elig12_all[elig12_all["size_grp"] != "Unknown"] if is_size else elig12_all
            r12_map = p12.groupby(list(cols), observed=False)[y12_col].agg(["size", "mean"]).to_dict("index")

            for key, g in pool.groupby(list(cols), observed=False):
                vals = key if isinstance(key, tuple) else (key,)
                if any(str(v) in ("Unknown", "Other/Unknown", "Other", "") for v in vals):
                    continue
                n_g = int(len(g))
                if n_g < min_n:
                    continue
                k_g = int(g[y24_col].sum())
                rate24 = k_g / n_g
                lo, hi = wilson_ci(k_g, n_g)
                lift = rate24 / base_rate if base_rate > 0 else np.nan
                delta_pts = (rate24 - base_rate) * 100.0
                pval = two_by_two_pvalue(k_g, n_g, k_tot, n_tot) if n_g >= 15 else np.nan
                # If two_by_two_pvalue returned NaN because 15<=n<20, still compute Fisher exact cleanly for combo discovery
                if pd.isna(pval) and n_g >= 15 and (n_tot - n_g) >= 15:
                    tab = np.array([[k_g, n_g - k_g], [k_tot - k_g, (n_tot - n_g) - (k_tot - k_g)]], dtype=int)
                    if (tab >= 0).all():
                        _, pval = fisher_exact(tab, alternative="two-sided")

                winners = g[g[y24_col] == 1].sort_values("peak_seats", ascending=False)
                med_m = float(winners[m_col].median()) if len(winners) else np.nan
                ex_win = "; ".join(
                    f"{r.client_name} ({int(r.peak_seats)} peak, {r[m_col]:.1f}m)"
                    for _, r in winners.head(3).iterrows()
                )
                r12_rec = r12_map.get(key)
                r12_val = float(r12_rec["mean"]) if (r12_rec and r12_rec["size"] >= min_n) else np.nan

                all_rows.append({
                    "cohort": cohort_lbl,
                    "n_features": len(cols),
                    "combo_type": ctype,
                    "combination": " + ".join(str(v) for v in vals),
                    "uses_seat_count": bool("seat_tier" in cols),
                    "is_size_combo": bool(is_size),
                    "n_eligible_24m": n_g,
                    "n_winners_24m": k_g,
                    "rate_24m": round(rate24, 4),
                    "ci_95_low": lo,
                    "ci_95_high": hi,
                    "rate_12m": round(r12_val, 4) if pd.notna(r12_val) else np.nan,
                    "baseline_rate": round(base_rate, 4),
                    "lift_vs_normal": round(lift, 2) if pd.notna(lift) else np.nan,
                    "delta_vs_normal_pts": round(delta_pts, 1),
                    "p_value": round(float(pval), 4) if pd.notna(pval) else np.nan,
                    "significant_p05": bool(pd.notna(pval) and pval < 0.05),
                    "median_months_to_hit": round(med_m, 1) if pd.notna(med_m) else np.nan,
                    "active_matching_now": int(act_counts.get(key, 0)),
                    "example_winners": ex_win,
                })

    out = pd.DataFrame(all_rows)
    if not out.empty:
        out = out.sort_values(
            ["cohort", "significant_p05", "lift_vs_normal", "n_eligible_24m"],
            ascending=[True, False, False, False],
        ).reset_index(drop=True)
    sig_n = int(out["significant_p05"].sum()) if not out.empty else 0
    log(f"[4 profiles] multi-feature combos discovered: {len(out):,} combinations ({sig_n} statistically significant at p<0.05)")
    return out


# ================================================================ Department Expansion Paths (Client Propensity Sec 5 style)
def build_dept_expansion_paths(cohort_1_3: pd.DataFrame, log=print) -> pd.DataFrame:
    """Per Industry and per Starting JP Category: % adding a 2nd dept after day 60, usual start & first added dept."""
    rows = []
    elig24 = cohort_1_3[cohort_1_3["y_5_24m"].notna()]

    for dim_col, dim_lbl, min_n in [("industry_group", "Industry Group", 25), ("start_jp_category", "Starting JP Category", 25)]:
        for grp, g in cohort_1_3.groupby(dim_col, observed=False):
            grp_s = str(grp)
            if grp_s in ("Unknown", "") or len(g) < min_n:
                continue
            exp = g[g["branched_after_60d"] == 1]
            if len(exp) < 5:
                continue
            st_vc = g.loc[g["start_jp_category"] != "Unknown", "start_jp_category"].value_counts(normalize=True)
            top_st = st_vc.index[0] if len(st_vc) else "Unknown"
            top_st_sh = float(st_vc.iloc[0]) if len(st_vc) else np.nan
            nx_vc = exp.loc[~exp["first_branch_dept"].isin(["None", "Unknown", top_st]), "first_branch_dept"].value_counts()
            top_nx = nx_vc.index[0] if len(nx_vc) else "None"
            top_nx_sh = float(nx_vc.iloc[0] / len(exp)) if len(nx_vc) else np.nan

            g24 = elig24[elig24[dim_col] == grp]
            r5_24 = float(g24["y_5_24m"].mean()) if len(g24) >= 15 else np.nan
            rows.append({
                "dimension": dim_lbl,
                "group": grp_s,
                "clients": int(len(g)),
                "expanded_n": int(len(exp)),
                "pct_added_2nd_dept": round(float(g["branched_after_60d"].mean()), 4),
                "usual_start_dept": top_st,
                "usual_start_share": round(top_st_sh, 3) if pd.notna(top_st_sh) else np.nan,
                "most_common_next_dept": top_nx,
                "next_dept_share_of_expanders": round(top_nx_sh, 3) if pd.notna(top_nx_sh) else np.nan,
                "reach5_24m": round(r5_24, 4) if pd.notna(r5_24) else np.nan,
            })

    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["dimension", "pct_added_2nd_dept"], ascending=[True, False]).reset_index(drop=True)
    log(f"[4 profiles] dept expansion paths: {len(out):,} groups")
    return out


# ================================================================ Orchestrator
def run(cohorts: dict, log=print) -> dict:
    conv = build_conversion_matrix(cohorts["cohort_1_3"], cohorts["cohort_5_9_clients"], log=log)
    profile_core, profile_size = build_icp_profiles(cohorts["cohort_1_3"], cohorts["cohort_5_9_clients"], log=log)
    rosters = build_winner_rosters(cohorts["cohort_1_3"], cohorts["cohort_5_9_clients"], log=log)
    km_summary = build_segment_km_summary(cohorts["cohort_1_3"], cohorts["current_1_3"], log=log)
    combos = build_feature_combinations(
        cohorts["cohort_1_3"], cohorts["cohort_5_9_clients"], cohorts["current_1_3"], cohorts["current_5_9"], log=log
    )
    dept_paths = build_dept_expansion_paths(cohorts["cohort_1_3"], log=log)
    return {
        "conversion_matrix": conv,
        "profile_core": profile_core,
        "profile_size": profile_size,
        "segment_km_summary": km_summary,
        "feature_combinations": combos,
        "dept_expansion_paths": dept_paths,
        **rosters,
    }
