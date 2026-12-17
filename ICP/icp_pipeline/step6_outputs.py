"""Step 6: Write formatted multi-sheet Excel workbook and cs-dashboard-ready JSON (strictly outside git)."""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import config

HEADER_FILL = PatternFill("solid", fgColor="003B71")  # Cloudstaff deep blue
HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Calibri", size=10)
TITLE_FONT = Font(name="Calibri", size=11, bold=True, color="003B71")

PCT_COLS = {
    "conversion_rate",
    "ci_95_low",
    "ci_95_high",
    "cohort_base_rate",
    "full_cohort_base_rate",
    "churn_rate_in_horizon",
    "base_rate",
    "rate_low",
    "rate_med",
    "rate_high",
    "cut_low_med",
    "cut_med_high",
    "prop_5_12m_p",
    "prop_5_24m_p",
    "prop_20_12m_p",
    "prop_20_24m_p",
    "pred_5_12m",
    "pred_5_24m",
    "actual_5_12m",
    "actual_5_24m",
    "avg_score",
    "pct_start_2_3",
    "reach5_6m",
    "reach5_12m",
    "reach5_18m",
    "reach5_24m",
    "retained_6m",
    "retained_12m",
    "retained_18m",
    "retained_24m",
    "reach20_24m",
    "rate_24m",
    "rate_12m",
    "baseline_rate",
    "pct_added_2nd_dept",
    "usual_start_share",
    "next_dept_share_of_expanders",
}
DEC1_COLS = {
    "median_months_to_hit",
    "median_months_to_5",
    "months_to_5",
    "months_to_20",
    "months_in_5_9",
    "age_years",
    "lookalike_5plus_score",
    "lookalike_20plus_score",
    "combined_icp_index",
    "delta_vs_normal_pts",
}
DEC2_COLS = {"lift_vs_avg", "lift_vs_normal", "vs_avg_pts"}
DEC3_COLS = {"cv_auc_lr", "cv_auc_client_lr", "cv_auc_lgbm", "p_value"}


def _clean_for_excel(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime("%Y-%m-%d").replace("NaT", "")
        elif isinstance(out[c].dtype, pd.CategoricalDtype):
            out[c] = out[c].astype(str)
    return out


def _format_sheet(ws, df: pd.DataFrame, freeze: str = "B2"):
    ws.freeze_panes = freeze
    if len(df) > 0 and len(df.columns) > 0:
        ws.auto_filter.ref = ws.dimensions

    for col_idx, col_name in enumerate(df.columns, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        # Column width heuristic
        sample_vals = df[col_name].dropna().astype(str).head(50)
        max_len = max([len(str(col_name))] + [len(v) for v in sample_vals]) if len(sample_vals) else len(str(col_name))
        if col_name.endswith("twins") or col_name.endswith("matching_traits") or col_name in ("detail", "note"):
            width = min(58, max(26, max_len + 2))
        elif col_name.endswith("_why") or col_name == "client_name":
            width = min(38, max(18, max_len + 2))
        else:
            width = min(28, max(11, max_len + 3))
        ws.column_dimensions[get_column_letter(col_idx)].width = width

        # Number formatting
        num_fmt = None
        if col_name in PCT_COLS:
            num_fmt = "0.0%"
        elif col_name in DEC1_COLS:
            num_fmt = "0.0"
        elif col_name in DEC2_COLS:
            num_fmt = "0.00"
        elif col_name in DEC3_COLS:
            num_fmt = "0.000"
        elif col_name in ("employees_adj", "eligible_clients", "winners", "n_eligible", "n_winners", "rows", "unique_clients", "positives", "positive_clients"):
            num_fmt = "#,##0"

        for row_idx in range(2, len(df) + 2):
            c = ws.cell(row=row_idx, column=col_idx)
            c.font = BODY_FONT
            if num_fmt:
                c.number_format = num_fmt

    ws.row_dimensions[1].height = 24


def _build_executive_summary(res: dict) -> pd.DataFrame:
    meta = res["meta"]
    conv = res["profiles"]["conversion_matrix"]
    mc = res["models"]["model_checks"]
    lk13 = res["models"]["lookalikes_1_3"]
    lk59 = res["models"]["lookalikes_5_9"]
    ms_audit = meta.get("mystaff_audit", {})

    rows = [
        ("Project", "ICP (Ideal Customer Profile) Analytics", meta.get("model_version", "")),
        ("As-Of Date", meta.get("as_of", ""), f"Built {dt.date.today().isoformat()}"),
        ("Historical Window", f"Strict 5-year window ({config.COHORT_START_DATE} to {meta.get('as_of')})", "Matches Client Propensity"),
        ("Entry & Milestone Hold Rules", f"Entry: {config.ENTRY_HOLD_DAYS}d consecutive hold | Milestone: {config.MILESTONE_HOLD_DAYS}d hold", "Horizons 6/12/18/24m measured strictly after entry hold (zero leakage)"),
        ("Industry Alignment Guard", f"Industry source used: {ms_audit.get('industry_source_used', 'unknown')}", f"Primary 12142026 mean match={ms_audit.get('primary_alignment', {}).get('mean_share')} | Fallback 10052026 mean match={(ms_audit.get('fallback_alignment') or {}).get('mean_share')}"),
        ("Custom_Division (Hubspot)", "Included from CONFIDENTIAL Mystaff 12142026.xlsx", "Verified aligned on 12142026; Brand (Cloudstaff vs OptiBPO) excluded"),
        ("Size Layer Survivorship Guard", "Employees / Revenue / Strategic Tier profiled ONLY within researched clients", "Prevents unresearched historical churned clients from inflating size-band lift"),
        ("", "", ""),
        ("HEADLINE CONVERSION RATES (Global, 2021+)", "Winners / Eligible (Rate) [95% CI]", "Median Months to Hit"),
    ]
    g_conv = conv[conv["region_cut"] == "Global"]
    for r in g_conv.itertuples():
        rate_s = f"{r.winners}/{r.eligible_clients} ({r.conversion_rate:.1%}) [{r.ci_95_low:.1%}–{r.ci_95_high:.1%}]" if pd.notna(r.conversion_rate) else "n/a"
        med_s = f"{r.median_months_to_hit:.1f}m ({r.modeling_status})" if pd.notna(r.median_months_to_hit) else r.modeling_status
        rows.append((f"{r.cohort} within {r.horizon_months}m", rate_s, med_s))

    rows.append(("", "", ""))
    rows.append(("MODEL QUALITY (5-fold CV)", "LR AUC / LightGBM AUC", "Actual Rate Low / Med / High"))
    for r in mc.itertuples():
        if r.fitted:
            auc_s = f"LR {r.cv_auc_lr:.3f} | LGBM {r.cv_auc_lgbm:.3f}" if pd.notna(r.cv_auc_lgbm) else f"LR {r.cv_auc_lr:.3f}"
            band_s = f"{r.rate_low:.1%} / {r.rate_med:.1%} / {r.rate_high:.1%} ({r.grain})"
            rows.append((r.model, auc_s, band_s))
        else:
            rows.append((r.model, "Not fitted", r.status))

    rows.append(("", "", ""))
    rows.append(("CURRENT ACTIVE LOOKALIKE UNIVERSE", "Count", "Strong Lookalike Matches"))
    s13_5 = int((lk13["lookalike_5plus_tier"] == "Strong Match").sum()) if not lk13.empty else 0
    s13_20 = int((lk13["lookalike_20plus_tier"] == "Strong Match").sum()) if not lk13.empty else 0
    s59_20 = int((lk59["lookalike_20plus_tier"] == "Strong Match").sum()) if not lk59.empty else 0
    rows.append(("Current Active 1-3 Seat Clients", f"{len(lk13):,} ({int(lk13['held_60d_in_band'].sum()):,} held >=60d)", f"5+ ICP Strong: {s13_5} | 20+ ICP Strong: {s13_20}"))
    rows.append(("Current Active 5-9 Seat Clients", f"{len(lk59):,} ({int(lk59['held_60d_in_band'].sum()):,} held >=60d)", f"20+ ICP Strong: {s59_20}"))

    return pd.DataFrame(rows, columns=["section_or_metric", "value", "detail"])


def _select_lookalike_1_3_cols(df: pd.DataFrame) -> pd.DataFrame:
    cols = [
        "shortcode",
        "client_name",
        "crm_company_id",
        "current_seats",
        "held_60d_in_band",
        "ever_5plus",
        "age_years",
        "combined_icp_index",
        "prop_5_12m_p",
        "prop_5_12m_band",
        "prop_5_24m_p",
        "prop_5_24m_band",
        "prop_5_24m_why",
        "lookalike_5plus_score",
        "lookalike_5plus_tier",
        "lookalike_5plus_matching_traits",
        "lookalike_5plus_top3_twins",
        "lookalike_20plus_score",
        "lookalike_20plus_tier",
        "lookalike_20plus_matching_traits",
        "lookalike_20plus_top3_twins",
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
        "hires_180d",
        "seat_change_180d",
        "emp_band",
        "employees_adj",
        "revenue_band",
        "strategic_tier_clean",
        "go_conservative_add",
        "go_optimistic_add",
        "go_aggressive_add",
    ]
    return df[[c for c in cols if c in df.columns]].copy()


def _select_lookalike_5_9_cols(df: pd.DataFrame) -> pd.DataFrame:
    cols = [
        "shortcode",
        "client_name",
        "crm_company_id",
        "current_seats",
        "held_60d_in_band",
        "ever_20plus",
        "age_years",
        "months_in_5_9",
        "combined_icp_index",
        "prop_20_12m_p",
        "prop_20_12m_band",
        "prop_20_24m_p",
        "prop_20_24m_band",
        "prop_20_24m_why",
        "lookalike_20plus_score",
        "lookalike_20plus_tier",
        "lookalike_20plus_matching_traits",
        "lookalike_20plus_top3_twins",
        "lookalike_20plus_matching_traits",
        "macro_region",
        "country",
        "region",
        "custom_division",
        "industry_group",
        "industry_sector",
        "start_jp_category",
        "start_jp_title_base",
        "dominant_jp_category_cur",
        "start_top_division",
        "n_depts_cur",
        "hires_180d",
        "seat_change_180d",
        "emp_band",
        "employees_adj",
        "revenue_band",
        "strategic_tier_clean",
        "go_conservative_add",
        "go_optimistic_add",
        "go_aggressive_add",
    ]
    # Preserve order without duplicates
    seen = set()
    ordered = [c for c in cols if c in df.columns and not (c in seen or seen.add(c))]
    return df[ordered].copy()


def _build_qa_and_dictionary(res: dict) -> pd.DataFrame:
    qa_df = pd.DataFrame(res["cohorts"]["qa"])
    qa_df.insert(0, "section", "QA Reconciliation")
    dict_rows = [
        ("Column Dictionary", "t0 / anchor_date_post_60d", 0, "End of the 60-day entry hold (start_date + 60d for 1-3; spell_start + 60d for 5-9). Horizons measured strictly after t0."),
        ("Column Dictionary", "30d milestone hold", 0, "Client must hold >=5 or >=20 seats for at least 30 consecutive days to count as a milestone (filters replacement overlap spikes)."),
        ("Column Dictionary", "elig_{h}m", 0, "Right-censoring indicator: 1 iff (as_of - t0) >= horizon_days + 30d so outcome can be observed cleanly."),
        ("Column Dictionary", "custom_division", 0, "HubSpot Custom_Division from CONFIDENTIAL Mystaff 12142026.xlsx (verified aligned; Brand excluded from models)."),
        ("Column Dictionary", "industry_group", 0, "18-group Cloudstaff taxonomy via common.industry.classify_frame (verified aligned via fallback guard when 12142026 fails check)."),
        ("Column Dictionary", "emp_band / revenue_band", 0, "Parsed from AMER/APAC Growth Opportunity workbooks with peak Cloudstaff seats subtracted; profiled strictly within researched subset."),
        ("Column Dictionary", "lookalike_*_score", 0, "0-100 weighted Gower similarity to top-5 closest historical winners (<=24m), normalized over mutually non-missing traits."),
        ("Column Dictionary", "lookalike_*_top3_twins", 0, "Top 3 closest historical winners with months-to-milestone and pairwise Gower similarity %."),
        ("Column Dictionary", "combined_icp_index", 0, "50/50 blend of 24m propensity percentile (when fitted) and Gower lookalike score for operational ranking."),
    ]
    dict_df = pd.DataFrame(dict_rows, columns=["section", "step", "rows", "note"])
    return pd.concat([qa_df, dict_df], ignore_index=True)


def write_workbook(res: dict, out_dir: Path | None = None, log=print) -> Path:
    dest_dir = config.OUTPUT_DIR if out_dir is None else Path(out_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = res["meta"]["as_of"]
    dest = dest_dir / f"{stamp}_ICP_Analytics_Workbook.xlsx"

    exec_sum = _build_executive_summary(res)
    conv = res["profiles"]["conversion_matrix"]
    km_sum = res["profiles"]["segment_km_summary"]
    combos = res["profiles"]["feature_combinations"]
    dept_paths = res["profiles"]["dept_expansion_paths"]
    prof_core = res["profiles"]["profile_core"]
    prof_size = res["profiles"]["profile_size"]
    w13_5 = res["profiles"]["winners_1_3_to_5"]
    w13_20 = res["profiles"]["winners_1_3_to_20"]
    w59_20 = res["profiles"]["winners_5_9_to_20"]
    lk_13 = _select_lookalike_1_3_cols(res["models"]["lookalikes_1_3"])
    lk_59 = _select_lookalike_5_9_cols(res["models"]["lookalikes_5_9"])
    scorecard = res["models"]["icp_profile_scorecard"]
    model_checks = res["models"]["model_checks"]
    model_factors = res["models"]["model_factors"]
    qa_dict = _build_qa_and_dictionary(res)

    sheets = [
        ("Executive Summary", exec_sum, "A2"),
        ("Cohort Conversion Rates", conv, "B2"),
        ("Segment KM Summary", km_sum, "C2"),
        ("Multi-Feature Combos", combos, "E2"),
        ("Dept Expansion Paths", dept_paths, "C2"),
        ("ICP Profile - Core", prof_core, "D2"),
        ("ICP Profile - Size Layer", prof_size, "D2"),
        ("Winners - 1-3 to 5+", w13_5, "C2"),
        ("Winners - 1-3 to 20+", w13_20, "C2"),
        ("Winners - 5-9 to 20+", w59_20, "C2"),
        ("Lookalikes - Current 1-3", lk_13, "C2"),
        ("Lookalikes - Current 5-9", lk_59, "C2"),
        ("ICP Profile Scorecard", scorecard, "B2"),
        ("Model Checks", model_checks, "B2"),
        ("Model Drivers", model_factors, "B2"),
        ("QA & Data Dictionary", qa_dict, "B2"),
    ]

    km_grad_cols = {"reach5_6m", "reach5_12m", "reach5_18m", "reach5_24m", "retained_6m", "retained_12m", "retained_18m", "retained_24m"}
    with pd.ExcelWriter(dest, engine="openpyxl") as xw:
        for name, df, freeze in sheets:
            clean = _clean_for_excel(df)
            clean.to_excel(xw, sheet_name=name[:31], index=False)
            ws = xw.sheets[name[:31]]
            _format_sheet(ws, clean, freeze=freeze)
            if name == "Segment KM Summary" and len(clean) > 1:
                rule = ColorScaleRule(
                    start_type="min", start_color="F8696B",
                    mid_type="percentile", mid_value=50, mid_color="FFEB84",
                    end_type="max", end_color="63BE7B",
                )
                for ci, cname in enumerate(clean.columns, start=1):
                    if cname in km_grad_cols:
                        col_ltr = get_column_letter(ci)
                        ws.conditional_formatting.add(f"{col_ltr}2:{col_ltr}{len(clean) + 1}", rule)

    log(f"[6 outputs] Excel workbook written -> {dest}")
    return dest


# ================================================================ cs-dashboard JSON export
def _json_safe(obj):
    """Recursively convert pandas/numpy scalars and NaN/Inf to strict JSON-safe primitives."""
    if obj is None:
        return None
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (pd.Timestamp, dt.date, dt.datetime)):
        return obj.isoformat()[:10]
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if pd.isna(obj):
        return None
    return str(obj)


def _df_to_records(df: pd.DataFrame) -> list[dict]:
    if df is None or df.empty:
        return []
    return [_json_safe(r) for r in df.to_dict("records")]


def write_dashboard_json(res: dict, out_dir: Path | None = None, log=print) -> Path:
    """Write cs-dashboard-compatible JSON ({meta, qa, rows, ...}) with zero NaN tokens."""
    dest_dir = config.OUTPUT_DIR if out_dir is None else Path(out_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = res["meta"]["as_of"]
    dest = dest_dir / f"{stamp}_icp_dashboard_data.json"

    # Build unified per-client rows for future interactive dashboard filtering
    c13_cols = [
        "shortcode", "client_name", "start_date", "t0", "macro_region", "country", "region",
        "custom_division", "industry_group", "industry_sector", "start_jp_category",
        "start_jp_title_base", "seats_d60", "n_depts_cur",
        "added_seat_in_60d", "early_leaver_in_60d", "has_size", "emp_band", "revenue_band",
        "strategic_tier_clean", "peak_seats", "current_seats", "hit_5_date", "hit_20_date",
        "months_to_5", "months_to_20",
        "elig_6m", "elig_12m", "elig_18m", "elig_24m",
        "y_5_6m", "y_5_12m", "y_5_18m", "y_5_24m",
        "y_20_6m", "y_20_12m", "y_20_18m", "y_20_24m",
        "churn_6m", "churn_12m", "churn_18m", "churn_24m",
    ]
    c13 = res["cohorts"]["cohort_1_3"]
    c13_rows = _df_to_records(c13[[c for c in c13_cols if c in c13.columns]])

    c59_cols = [
        "shortcode", "client_name", "start_date", "t0", "macro_region", "country", "region",
        "custom_division", "industry_group", "industry_sector", "start_jp_category",
        "start_jp_title_base", "dominant_jp_category_cur", "seats_at_t0", "n_depts_cur",
        "hires_180d", "seat_change_180d", "has_size", "emp_band", "revenue_band",
        "strategic_tier_clean", "peak_seats", "current_seats", "hit_20_date", "months_to_20",
        "elig_6m", "elig_12m", "elig_18m", "elig_24m",
        "y_20_6m", "y_20_12m", "y_20_18m", "y_20_24m",
        "churn_6m", "churn_12m", "churn_18m", "churn_24m",
    ]
    c59 = res["cohorts"]["cohort_5_9_clients"]
    c59_rows = _df_to_records(c59[[c for c in c59_cols if c in c59.columns]])

    payload = _json_safe({
        "meta": {
            "title": "Cloudstaff ICP Analytics",
            "subtitle": "Ideal Customer Profile & Lookalike Scoring (2021+)",
            "source": f"{config.ENGAGEMENT_FILE} + {config.MYSTAFF_FILE}",
            "extract": res["meta"]["as_of"],
            "first_month": config.COHORT_START_DATE[:7],
            "last_month": res["meta"]["as_of"][:7],
            "cohort_start": config.COHORT_START_DATE,
            "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "model_version": res["meta"]["model_version"],
            "mystaff_audit": res["meta"]["mystaff_audit"],
        },
        "qa": res["cohorts"]["qa"],
        "rows": c13_rows,
        "cohort_5_9_rows": c59_rows,
        "conversion_matrix": _df_to_records(res["profiles"]["conversion_matrix"]),
        "segment_km_summary": _df_to_records(res["profiles"]["segment_km_summary"]),
        "feature_combinations": _df_to_records(res["profiles"]["feature_combinations"]),
        "dept_expansion_paths": _df_to_records(res["profiles"]["dept_expansion_paths"]),
        "model_checks": _df_to_records(res["models"]["model_checks"]),
        "model_factors": _df_to_records(res["models"]["model_factors"]),
        "lookalikes_1_3": _df_to_records(_select_lookalike_1_3_cols(res["models"]["lookalikes_1_3"])),
        "lookalikes_5_9": _df_to_records(_select_lookalike_5_9_cols(res["models"]["lookalikes_5_9"])),
    })

    dest.write_text(json.dumps(payload, allow_nan=False, indent=2), encoding="utf-8")
    log(f"[6 outputs] cs-dashboard JSON written -> {dest}")
    return dest
