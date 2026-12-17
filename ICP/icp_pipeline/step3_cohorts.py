"""Step 3: Daily seat timeline, 30-day held milestones, 60-day held cohorts, and current active scoring sets.

Cohorts (strict 5-year window, 2021+, right-censored per horizon h in {6, 12, 18, 24}m):
  - Cohort 1-3 (start): active with 1-3 seats at day 30 & day 60, never >=4 in first 60d;
      anchor t0 = start_date + 60d; targets: 30d-held 5+ (Cohort A) and 30d-held 20+ (Cohort B).
  - Cohort 5-9 (dual grain):
      * Client-level: first >=60d consecutive spell entirely in [5, 9] seats (never >=20 before),
        anchor t0 = spell_start + 60d >= 2021-01-01; target: 30d-held 20+ (Cohort C).
      * Snapshot-level: every 90d while holding 5-9 seats (after initial 60d hold, never >=20 before,
        snap_date >= 2021-01-01) for the 5-9 -> 20+ propensity model.
  - Current active clients (as of extract date): 1-3 seat and 5-9 seat scoring universes with identical features.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import config
from icp_pipeline.step2_enrich import industry_fit_map


# ================================================================ Daily Timeline & Held Runs
def build_timeline(engagement: pd.DataFrame, as_of: pd.Timestamp, log=print) -> pd.DataFrame:
    """Exact daily active seat count per client on every date where headcount changes."""
    eng = engagement[engagement["start"] <= as_of].copy()
    is_active = eng["end"].isna() | (eng["end"] >= as_of)
    starts = eng[["shortcode", "start"]].rename(columns={"start": "date"}).assign(delta=1)
    # Note: an engagement ending on date D is active through D-1 (or if exit is processed on D, delta=-1 on D).
    # Matches Client Propensity step3_features.build_timeline exactly.
    ends = (
        eng.loc[~is_active, ["shortcode", "end"]]
        .rename(columns={"end": "date"})
        .assign(delta=-1)
    )
    tl = (
        pd.concat([starts, ends], ignore_index=True)
        .groupby(["shortcode", "date"], as_index=False)["delta"]
        .sum()
        .sort_values(["shortcode", "date"])
        .reset_index(drop=True)
    )
    tl["active_staff"] = tl.groupby("shortcode")["delta"].cumsum()
    tl = tl.drop(columns="delta")
    tl["shortcode"] = tl["shortcode"].astype(str)

    assert (tl["active_staff"] >= 0).all(), "Negative headcount detected in timeline!"
    log(
        f"[3 cohorts] daily timeline: {len(tl):,} change events across {tl['shortcode'].nunique():,} clients "
        f"(active placements: {int(is_active.sum()):,})"
    )
    return tl


def held_run_starts(
    timeline: pd.DataFrame,
    n: int,
    hold_days: int = config.MILESTONE_HOLD_DAYS,
    as_of: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Start date of every run at >= n seats lasting at least `hold_days` consecutive days."""
    today = config.as_of() if as_of is None else as_of
    sc = timeline["shortcode"]
    above = timeline["active_staff"] >= n
    prev_above = above.groupby(sc).shift(fill_value=False).astype(bool)
    run_start = above & ~prev_above
    run_end = timeline["date"].where(~above & prev_above).groupby(sc).bfill()
    runs = pd.DataFrame({
        "shortcode": sc[run_start],
        "run_start": timeline.loc[run_start, "date"],
        "run_end": run_end[run_start].fillna(today),
    })
    runs["hold_len"] = (runs["run_end"] - runs["run_start"]).dt.days
    return runs.loc[runs["hold_len"] >= hold_days, ["shortcode", "run_start"]].reset_index(drop=True)


def held_band_spells(
    timeline: pd.DataFrame,
    lo: int,
    hi: int,
    hold_days: int = config.ENTRY_HOLD_DAYS,
    as_of: pd.Timestamp | None = None,
) -> pd.DataFrame:
    """Every consecutive spell where `lo <= active_staff <= hi` for at least `hold_days` days.

    Returns columns: shortcode, spell_start, spell_end, qual_date (spell_start + hold_days).
    """
    today = config.as_of() if as_of is None else as_of
    sc = timeline["shortcode"]
    in_band = timeline["active_staff"].between(lo, hi)
    prev_in = in_band.groupby(sc).shift(fill_value=False).astype(bool)
    s_start = in_band & ~prev_in
    s_end = timeline["date"].where(~in_band & prev_in).groupby(sc).bfill()
    spells = pd.DataFrame({
        "shortcode": sc[s_start],
        "spell_start": timeline.loc[s_start, "date"],
        "spell_end": s_end[s_start].fillna(today),
    })
    spells["spell_days"] = (spells["spell_end"] - spells["spell_start"]).dt.days
    spells = spells[spells["spell_days"] >= hold_days].copy()
    spells["qual_date"] = spells["spell_start"] + pd.Timedelta(days=hold_days)
    return spells.reset_index(drop=True)


def seats_as_of(timeline: pd.DataFrame, queries: pd.DataFrame, date_col: str = "q_date") -> pd.Series:
    """Point-in-time seat count for each (shortcode, date_col) row via backward as-of merge."""
    tl = timeline[["shortcode", "date", "active_staff"]].copy()
    tl["shortcode"] = tl["shortcode"].astype(str)
    tl["date"] = pd.to_datetime(tl["date"]).astype("datetime64[ns]")
    tl = tl.sort_values("date")
    q = queries[["shortcode", date_col]].copy()
    q["shortcode"] = q["shortcode"].astype(str)
    q[date_col] = pd.to_datetime(q[date_col]).astype("datetime64[ns]")
    q["_idx"] = queries.index
    q = q.sort_values(date_col)
    m = pd.merge_asof(
        q,
        tl.rename(columns={"date": date_col}),
        on=date_col,
        by="shortcode",
        direction="backward",
    )
    return m.set_index("_idx")["active_staff"].reindex(queries.index).fillna(0).astype(int)


def build_churn_spells(timeline: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """Zero-headcount spells lasting > CHURN_GRACE_DAYS."""
    tl = timeline[["shortcode", "date", "active_staff"]].copy()
    prev = tl.groupby("shortcode")["active_staff"].shift()
    pos = tl["active_staff"].gt(0).astype(int)
    had_before = pos.groupby(tl["shortcode"]).cumsum() - pos
    tl["zero_hit"] = tl["active_staff"].le(0) & prev.gt(0)
    tl["reactivate"] = tl["active_staff"].gt(0) & prev.le(0) & had_before.gt(0)
    tl["next_return"] = tl["date"].where(tl["reactivate"]).groupby(tl["shortcode"]).bfill()
    spells = tl.loc[tl["zero_hit"], ["shortcode", "date", "next_return"]].rename(columns={"date": "zero_start"})
    spells["gap_days"] = (spells["next_return"].fillna(as_of) - spells["zero_start"]).dt.days
    spells["is_churn"] = spells["gap_days"] > config.CHURN_GRACE_DAYS
    return spells[spells["is_churn"]].reset_index(drop=True)


# ================================================================ Helper: Client Master Attributes
def build_client_master(
    engagement: pd.DataFrame,
    timeline: pd.DataFrame,
    mystaff: pd.DataFrame,
    growth_opp: pd.DataFrame,
    as_of: pd.Timestamp,
    log=print,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per external client with lifecycle dates, peak/current seats, starting role, firmographics, and size."""
    agg = (
        timeline.groupby("shortcode")
        .agg(
            start_date=("date", "first"),
            last_change_date=("date", "last"),
            current_seats=("active_staff", "last"),
            peak_seats=("active_staff", "max"),
        )
        .reset_index()
    )
    agg["days_observed"] = (as_of - agg["start_date"]).dt.days

    # First held dates for milestones 5, 10, 20
    for n in (5, 10, 20):
        runs = held_run_starts(timeline, n, config.MILESTONE_HOLD_DAYS, as_of)
        first_hit = runs.groupby("shortcode")["run_start"].min()
        agg[f"first_held_{n}_date"] = pd.to_datetime(agg["shortcode"].map(first_hit.to_dict()))

    # Starting JP Category, JP Title Base, Top Division (first 60 days — aligns with 2-month hold)
    agg["shortcode"] = agg["shortcode"].astype(str)
    eng_s = engagement.copy()
    eng_s["shortcode"] = eng_s["shortcode"].astype(str)
    eng_w = eng_s.merge(agg[["shortcode", "start_date"]], on="shortcode", how="inner")
    eng_w["hire_day"] = (eng_w["start"] - eng_w["start_date"]).dt.days
    eng_w["exit_day"] = (eng_w["end"] - eng_w["start_date"]).dt.days.where(~eng_w["is_active"])

    # Replacement flag per hire (start within REPLACE_WINDOW_DAYS of any prior exit on the same client)
    exits_by_sc = eng_w.loc[~eng_w["is_active"], ["shortcode", "end"]].groupby("shortcode")["end"].apply(
        lambda s: np.sort(s.to_numpy(dtype="datetime64[D]"))
    )
    rep_flags = []
    win = np.timedelta64(config.REPLACE_WINDOW_DAYS, "D")
    for sc, st_dt in zip(eng_w["shortcode"], eng_w["start"].to_numpy(dtype="datetime64[D]")):
        ex = exits_by_sc.get(sc)
        if ex is None or len(ex) == 0:
            rep_flags.append(False)
        else:
            idx = np.searchsorted(ex, st_dt, side="right") - 1
            rep_flags.append(bool(idx >= 0 and (st_dt - ex[idx]) <= win))
    eng_w["is_replacement"] = rep_flags

    # Starting role_group (most hires in first 60 days; ties -> earliest hire, then name)
    early_roles = eng_w[(eng_w["hire_day"] <= config.ENTRY_HOLD_DAYS) & eng_w["role_group"].notna()]
    rg = (
        early_roles.groupby(["shortcode", "role_group"])
        .agg(n=("hire_day", "size"), first=("hire_day", "min"))
        .reset_index()
        .sort_values(["shortcode", "n", "first", "role_group"], ascending=[True, False, True, True])
        .drop_duplicates("shortcode")
        .set_index("shortcode")["role_group"]
    )
    early_titles = eng_w[(eng_w["hire_day"] <= config.ENTRY_HOLD_DAYS) & eng_w["jp_title_base"].notna()]
    tb = (
        early_titles.groupby(["shortcode", "jp_title_base"])
        .agg(n=("hire_day", "size"), first=("hire_day", "min"))
        .reset_index()
        .sort_values(["shortcode", "n", "first", "jp_title_base"], ascending=[True, False, True, True])
        .drop_duplicates("shortcode")
        .set_index("shortcode")["jp_title_base"]
    )
    early_div = eng_w[eng_w["hire_day"] <= config.ENTRY_HOLD_DAYS]
    td = (
        early_div.groupby(["shortcode", "top_division"])
        .agg(n=("hire_day", "size"), first=("hire_day", "min"))
        .reset_index()
        .sort_values(["shortcode", "n", "first", "top_division"], ascending=[True, False, True, True])
        .drop_duplicates("shortcode")
        .set_index("shortcode")["top_division"]
    )

    agg["start_jp_category"] = agg["shortcode"].map(rg).fillna("Unknown").astype(str)
    agg["start_jp_title_base"] = agg["shortcode"].map(tb).fillna("Unknown").astype(str)
    agg["start_top_division"] = agg["shortcode"].map(td).fillna("Unknown").astype(str)

    # Department entry table (first hire day per client x role_group)
    dept_entered = (
        eng_w.loc[eng_w["role_group"].notna(), ["shortcode", "role_group", "start", "hire_day"]]
        .sort_values(["shortcode", "role_group", "start"])
        .drop_duplicates(["shortcode", "role_group"])
        .rename(columns={"start": "entered_date", "hire_day": "entered_day"})
        .reset_index(drop=True)
    )

    # First new department added AFTER the 60-day launch hold (excluding launch departments)
    launch_depts = set(zip(early_roles["shortcode"], early_roles["role_group"]))
    post_depts = dept_entered[
        (dept_entered["entered_day"] > config.ENTRY_HOLD_DAYS)
        & (~pd.Series(list(zip(dept_entered["shortcode"], dept_entered["role_group"])), index=dept_entered.index).isin(launch_depts))
    ].sort_values(["shortcode", "entered_day", "role_group"])
    first_br = post_depts.drop_duplicates("shortcode", keep="first").set_index("shortcode")
    agg["first_branch_dept"] = agg["shortcode"].map(first_br["role_group"].to_dict()).fillna("None").astype(str)
    agg["first_branch_day"] = agg["shortcode"].map(first_br["entered_day"].to_dict())
    agg["branched_after_60d"] = (agg["first_branch_dept"] != "None").astype(int)

    # Merge MyStaff firmographics + Custom_Division (Hubspot)
    ms_cols = [
        "shortcode",
        "client_name",
        "crm_company_id",
        "active_flag",
        "industry_group",
        "industry_sector",
        "industry_source",
        "region",
        "country",
        "macro_region",
        "custom_division",
        "mystaff_total_staff",
    ]
    ms = mystaff[[c for c in ms_cols if c in mystaff.columns]].drop_duplicates("shortcode").copy()
    ms["shortcode"] = ms["shortcode"].astype(str)
    agg = agg.merge(ms, on="shortcode", how="left")

    # Fill client_name fallback from engagement list
    eng_names = engagement.dropna(subset=["client_name_eng"]).drop_duplicates("shortcode").set_index("shortcode")["client_name_eng"]
    agg["client_name"] = agg["client_name"].fillna(agg["shortcode"].map(eng_names)).fillna(agg["shortcode"])
    for col in ("industry_group", "industry_sector", "country", "custom_division"):
        agg[col] = agg[col].fillna("Unknown").astype(str)
    agg["macro_region"] = agg["macro_region"].fillna("Other/Unknown").astype(str)
    agg["region"] = agg["region"].fillna("Unknown").astype(str)

    # Model-level groupings (pool small categories cleanly)
    fit_map = industry_fit_map(agg.loc[agg["industry_group"] != "Unknown", "industry_group"])
    agg["industry_fit"] = agg["industry_group"].map(fit_map).fillna("Unknown")

    top_depts = list(agg.loc[agg["start_jp_category"] != "Unknown", "start_jp_category"].value_counts().index[: config.TOP_START_DEPTS])
    agg["start_jp_category_grp"] = np.where(
        agg["start_jp_category"].eq("Unknown"),
        "Unknown",
        np.where(agg["start_jp_category"].isin(top_depts), agg["start_jp_category"], "Other"),
    )

    top_divs = list(agg.loc[agg["custom_division"] != "Unknown", "custom_division"].value_counts().index[: config.TOP_CUSTOM_DIVISIONS])
    agg["custom_division_grp"] = np.where(
        agg["custom_division"].eq("Unknown"),
        "Unknown",
        np.where(agg["custom_division"].isin(top_divs), agg["custom_division"], "Other"),
    )

    # Merge Enriched Size Layer (Growth Opportunity) + subtract peak Cloudstaff seats (with audit-hardened guard)
    if growth_opp is not None and not growth_opp.empty:
        go = growth_opp.copy()
        agg = agg.merge(go, on="shortcode", how="left")
        raw_emp = agg["employees_raw"].fillna("").astype(str)
        onshore_only = raw_emp.str.contains(r"\bonshore\b", case=False)
        excl_cs = raw_emp.str.contains(r"\bexclud\w*\b.{0,25}\b(?:cloudstaff|offshore)\b", case=False)
        incl_ours = raw_emp.str.contains(r"\b(?:cloudstaff|offshore)\b", case=False) & ~onshore_only & ~excl_cs
        own_emp = agg["employees_parsed"] - agg["peak_seats"].fillna(0)
        # Never clip <= 0 to 1 (avoids misclassifying a 60-person company with 66 CS seats into '1-10'): mark Unknown
        own_emp = own_emp.where(own_emp > 0, np.nan)
        emp_adj = agg["employees_parsed"].where(onshore_only | excl_cs, own_emp).where(~incl_ours)
        agg["employees_adj"] = emp_adj
        agg["emp_band"] = (
            pd.cut(emp_adj, bins=config.SIZE_BAND_EDGES, labels=config.SIZE_BAND_LABELS)
            .astype("string")
            .fillna("Unknown")
        )
        emp_ord_map = {lbl: i + 1 for i, lbl in enumerate(config.SIZE_BAND_LABELS)}
        agg["emp_band_ord"] = agg["emp_band"].map(emp_ord_map)
        agg["revenue_band"] = agg["revenue_band"].fillna("Unknown").astype(str)
        agg["revenue_band_ord"] = agg["revenue_band_order"]
        agg["strategic_tier_clean"] = agg["strategic_tier_clean"].fillna("Unknown").astype(str)
        agg["has_size"] = agg["emp_band"].ne("Unknown") | agg["revenue_band"].ne("Unknown")
    else:
        agg["employees_adj"] = np.nan
        agg["emp_band"] = "Unknown"
        agg["emp_band_ord"] = np.nan
        agg["revenue_band"] = "Unknown"
        agg["revenue_band_ord"] = np.nan
        agg["strategic_tier_clean"] = "Unknown"
        agg["has_size"] = False

    log(
        f"[3 cohorts] client master: {len(agg):,} clients | active now {(agg['current_seats'] > 0).sum():,} | "
        f"has_size {int(agg['has_size'].sum()):,} ({agg['has_size'].mean():.0%})"
    )
    return agg, eng_w, dept_entered


# ================================================================ Point-in-time feature builder
def point_in_time_features(
    anchors: pd.DataFrame,
    timeline: pd.DataFrame,
    eng_w: pd.DataFrame,
    dept_entered: pd.DataFrame,
    date_col: str = "t0",
) -> pd.DataFrame:
    """Compute strictly leak-free behavioral features observed on or before `date_col`."""
    q = anchors[["shortcode", date_col]].copy().reset_index(drop=True)
    q["seats_at_t0"] = seats_as_of(timeline, q, date_col=date_col)
    q["d_minus_180"] = q[date_col] - pd.Timedelta(days=180)
    q["seats_180d_ago"] = seats_as_of(timeline, q, date_col="d_minus_180")
    q["seat_change_180d"] = q["seats_at_t0"] - q["seats_180d_ago"]

    # Hires, exits, replacements in last 180d (and first 60d / total up to t0)
    h = q[["shortcode", date_col]].reset_index().merge(
        eng_w[["shortcode", "start", "end", "is_active", "is_replacement"]],
        on="shortcode",
        how="left",
    )
    in_180 = h["start"].notna() & (h["start"] <= h[date_col]) & (h["start"] > h[date_col] - pd.Timedelta(days=180))
    ex_180 = (~h["is_active"].fillna(True)) & h["end"].notna() & (h["end"] <= h[date_col]) & (h["end"] > h[date_col] - pd.Timedelta(days=180))
    in_60 = h["start"].notna() & (h["start"] <= h[date_col]) & (h["start"] > h[date_col] - pd.Timedelta(days=60))
    ex_60 = (~h["is_active"].fillna(True)) & h["end"].notna() & (h["end"] <= h[date_col]) & (h["end"] > h[date_col] - pd.Timedelta(days=60))

    q["hires_180d"] = h.loc[in_180].groupby("index").size().reindex(q.index, fill_value=0).astype(int)
    q["exits_180d"] = h.loc[ex_180].groupby("index").size().reindex(q.index, fill_value=0).astype(int)
    q["replacements_180d"] = h.loc[in_180 & h["is_replacement"].fillna(False)].groupby("index").size().reindex(q.index, fill_value=0).astype(int)
    q["hires_60d"] = h.loc[in_60].groupby("index").size().reindex(q.index, fill_value=0).astype(int)
    q["exits_60d"] = h.loc[ex_60].groupby("index").size().reindex(q.index, fill_value=0).astype(int)
    q["replacements_60d"] = h.loc[in_60 & h["is_replacement"].fillna(False)].groupby("index").size().reindex(q.index, fill_value=0).astype(int)

    # Departments entered on or before t0
    d = q[["shortcode", date_col]].reset_index().merge(dept_entered[["shortcode", "role_group", "entered_date"]], on="shortcode", how="left")
    d_ok = d["entered_date"].notna() & (d["entered_date"] <= d[date_col])
    q["n_depts_cur"] = d.loc[d_ok].groupby("index")["role_group"].nunique().reindex(q.index, fill_value=0).astype(int)
    q["multi_dept_cur"] = (q["n_depts_cur"] >= 2).astype(int)

    # Current dominant JP category held on t0 (for active/snapshot scoring)
    cur_eng = q[["shortcode", date_col]].reset_index().merge(
        eng_w[["shortcode", "start", "end", "is_active", "role_group"]], on="shortcode", how="left"
    )
    active_at_t0 = (
        cur_eng["start"].notna()
        & (cur_eng["start"] <= cur_eng[date_col])
        & (cur_eng["is_active"].fillna(False) | (cur_eng["end"] > cur_eng[date_col]))
        & cur_eng["role_group"].notna()
    )
    dom = (
        cur_eng.loc[active_at_t0]
        .groupby(["index", "role_group"])
        .size()
        .reset_index(name="n")
        .sort_values(["index", "n", "role_group"], ascending=[True, False, True])
        .drop_duplicates("index")
        .set_index("index")["role_group"]
    )
    q["dominant_jp_category_cur"] = q.index.map(dom).fillna("Unknown").astype(str)

    return q.drop(columns=["shortcode", date_col, "d_minus_180"])


# ================================================================ Outcome attach helper
def attach_horizon_outcomes(
    df: pd.DataFrame,
    timeline: pd.DataFrame,
    churn_spells: pd.DataFrame,
    targets: tuple[int, ...],
    as_of: pd.Timestamp,
    date_col: str = "t0",
) -> pd.DataFrame:
    """Attach strictly right-censored 6/12/18/24m outcomes (30d-held milestone + churn) after `date_col`."""
    out = df.copy().reset_index(drop=True)
    out["obs_days_after_t0"] = (as_of - out[date_col]).dt.days

    # Milestone hits strictly after t0
    for target in targets:
        runs = held_run_starts(timeline, target, config.MILESTONE_HOLD_DAYS, as_of)
        q = out[["shortcode", date_col]].reset_index().merge(runs, on="shortcode", how="inner")
        q = q[q["run_start"] > q[date_col]]
        first_after = q.groupby("index")["run_start"].min()
        hit_dt = out.index.map(first_after.to_dict())
        out[f"hit_{target}_date"] = pd.to_datetime(hit_dt)
        days_to = (out[f"hit_{target}_date"] - out[date_col]).dt.days
        out[f"months_to_{target}"] = (days_to / config.MONTH_DAYS).round(1)
        # Kaplan-Meier duration & event indicator (non-hitters censored at observation end, avoiding churn-censor inflation)
        out[f"km_{target}_event"] = days_to.notna().astype(int)
        out[f"km_{target}_days"] = days_to.fillna(out["obs_days_after_t0"]).clip(lower=0).astype(float)

        for h in config.HORIZONS_MONTHS:
            hd = config.horizon_days(h)
            elig = out["obs_days_after_t0"] >= (hd + config.MILESTONE_HOLD_DAYS)
            out[f"elig_{h}m"] = elig.astype(int)
            reached = days_to.notna() & (days_to <= hd)
            out[f"y_{target}_{h}m"] = np.where(elig, reached.astype(float), np.nan)

    # Churn after t0 within each horizon + KM retention duration/event
    cs = out[["shortcode", date_col]].reset_index().merge(churn_spells[["shortcode", "zero_start"]], on="shortcode", how="inner")
    cs = cs[cs["zero_start"] > cs[date_col]]
    first_churn = cs.groupby("index")["zero_start"].min()
    churn_days = (pd.to_datetime(out.index.map(first_churn.to_dict())) - out[date_col]).dt.days
    out["km_churn_event"] = churn_days.notna().astype(int)
    out["km_churn_days"] = churn_days.fillna(out["obs_days_after_t0"]).clip(lower=0).astype(float)
    for h in config.HORIZONS_MONTHS:
        hd = config.horizon_days(h)
        elig = out["obs_days_after_t0"] >= (hd + config.MILESTONE_HOLD_DAYS)
        out[f"churn_{h}m"] = np.where(elig, (churn_days.notna() & (churn_days <= hd)).astype(float), np.nan)

    return out


# ================================================================ Build Cohorts A, B, C & Current Active
def build_cohort_1_3(
    master: pd.DataFrame,
    timeline: pd.DataFrame,
    eng_w: pd.DataFrame,
    dept_entered: pd.DataFrame,
    churn_spells: pd.DataFrame,
    as_of: pd.Timestamp,
    log=print,
) -> pd.DataFrame:
    """Clients starting 2021+ with 1-3 seats held at day 30 & day 60, never >=4 in days 0..60."""
    min_start = pd.Timestamp(config.COHORT_START_DATE)
    cand = master[(master["start_date"] >= min_start) & (master["days_observed"] >= config.ENTRY_HOLD_DAYS)].copy()
    cand["d30"] = cand["start_date"] + pd.Timedelta(days=config.LAUNCH_CHECK_DAY)
    cand["t0"] = cand["start_date"] + pd.Timedelta(days=config.ENTRY_HOLD_DAYS)
    cand["seats_d30"] = seats_as_of(timeline, cand, date_col="d30")
    cand["seats_d60"] = seats_as_of(timeline, cand, date_col="t0")

    # Max seats anywhere in [start_date, t0]
    tl_c = timeline.merge(cand[["shortcode", "start_date", "t0"]], on="shortcode", how="inner")
    tl_c = tl_c[(tl_c["date"] >= tl_c["start_date"]) & (tl_c["date"] <= tl_c["t0"])]
    max_60 = tl_c.groupby("shortcode")["active_staff"].max()
    min_30_60 = tl_c[tl_c["date"] >= tl_c["start_date"] + pd.Timedelta(days=config.LAUNCH_CHECK_DAY)].groupby("shortcode")["active_staff"].min()
    cand["max_seats_0_60d"] = cand["shortcode"].map(max_60).fillna(0).astype(int)
    cand["min_seats_30_60d"] = cand["shortcode"].map(min_30_60).fillna(cand["seats_d30"]).astype(int)

    qual = cand[
        cand["seats_d30"].between(1, 3)
        & cand["seats_d60"].between(1, 3)
        & (cand["max_seats_0_60d"] <= 3)
        & (cand["min_seats_30_60d"] >= 1)
    ].copy().reset_index(drop=True)

    pit = point_in_time_features(qual, timeline, eng_w, dept_entered, date_col="t0")
    qual = pd.concat([qual.drop(columns=["d30"]), pit], axis=1)
    qual["seats_band_num"] = qual["seats_d60"].astype(float)
    qual["added_seat_in_60d"] = (qual["seats_d60"] > qual["seats_d30"]).astype(int)
    qual["early_leaver_in_60d"] = (qual["exits_60d"] > 0).astype(int)
    qual["age_years"] = config.ENTRY_HOLD_DAYS / 365.25
    qual["log_seats"] = np.log1p(qual["seats_d60"])

    qual = attach_horizon_outcomes(qual, timeline, churn_spells, targets=(5, 20), as_of=as_of, date_col="t0")
    log(
        f"[3 cohorts] Cohort 1-3 start (2021+, 60d held): {len(qual):,} clients | "
        f"12m->5+: {int(qual['y_5_12m'].sum())}/{int(qual['elig_12m'].sum())} | "
        f"24m->5+: {int(qual['y_5_24m'].sum())}/{int(qual['elig_24m'].sum())} | "
        f"24m->20+: {int(qual['y_20_24m'].sum())}/{int(qual['elig_24m'].sum())}"
    )
    return qual


def build_cohort_5_9(
    master: pd.DataFrame,
    timeline: pd.DataFrame,
    eng_w: pd.DataFrame,
    dept_entered: pd.DataFrame,
    churn_spells: pd.DataFrame,
    as_of: pd.Timestamp,
    log=print,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cohort C (5-9 -> 20+): both client-level (first 60d hold) and 90-day snapshot grain (2021+)."""
    min_dt = pd.Timestamp(config.COHORT_START_DATE)
    spells = held_band_spells(timeline, lo=5, hi=9, hold_days=config.ENTRY_HOLD_DAYS, as_of=as_of)

    # Filter out spells where client already reached 20+ (held 30d) before qual_date
    first_20 = master.set_index("shortcode")["first_held_20_date"].to_dict()
    spells["first_20"] = pd.to_datetime(spells["shortcode"].map(first_20))
    spells = spells[spells["first_20"].isna() | (spells["first_20"] > spells["qual_date"])].copy()

    # Keep only spells whose qualification date is in 2021+
    spells_2021 = spells[spells["qual_date"] >= min_dt].copy()

    # --- Grain 1: Client-level (first qualifying 60d hold in 5-9)
    first_spell = (
        spells_2021.sort_values(["shortcode", "qual_date"])
        .drop_duplicates("shortcode", keep="first")
        .rename(columns={"qual_date": "t0"})
        .reset_index(drop=True)
    )
    c59 = first_spell[["shortcode", "spell_start", "t0"]].merge(master, on="shortcode", how="inner")
    pit = point_in_time_features(c59, timeline, eng_w, dept_entered, date_col="t0")
    c59 = pd.concat([c59, pit], axis=1)
    c59["seats_band_num"] = c59["seats_at_t0"].astype(float)
    c59["age_years"] = ((c59["t0"] - c59["start_date"]).dt.days / 365.25).clip(lower=0)
    c59["months_in_5_9"] = ((c59["t0"] - c59["spell_start"]).dt.days / config.MONTH_DAYS).round(1)
    c59["log_seats"] = np.log1p(c59["seats_at_t0"])
    c59 = attach_horizon_outcomes(c59, timeline, churn_spells, targets=(20,), as_of=as_of, date_col="t0")

    # --- Grain 2: 90-day snapshots while holding 5-9 seats (aligned strictly to the same 2021+ qualifying clients)
    snap_rows = []
    for r in spells_2021.itertuples():
        # Step every SNAP_STEP_DAYS from qual_date up to spell_end (only keeping snap_date >= min_dt)
        d = r.qual_date
        while d <= r.spell_end:
            if d >= min_dt and (pd.isna(r.first_20) or r.first_20 > d):
                snap_rows.append({
                    "shortcode": r.shortcode,
                    "spell_start": r.spell_start,
                    "t0": d,
                })
            d = d + pd.Timedelta(days=config.SNAP_STEP_DAYS)

    snaps = pd.DataFrame(snap_rows)
    if not snaps.empty:
        snaps = snaps.drop_duplicates(["shortcode", "t0"]).merge(master, on="shortcode", how="inner")
        pit_s = point_in_time_features(snaps, timeline, eng_w, dept_entered, date_col="t0")
        snaps = pd.concat([snaps.reset_index(drop=True), pit_s], axis=1)
        snaps = snaps[snaps["seats_at_t0"].between(5, 9)].reset_index(drop=True)
        snaps["seats_band_num"] = snaps["seats_at_t0"].astype(float)
        snaps["age_years"] = ((snaps["t0"] - snaps["start_date"]).dt.days / 365.25).clip(lower=0)
        snaps["months_in_5_9"] = ((snaps["t0"] - snaps["spell_start"]).dt.days / config.MONTH_DAYS).round(1)
        snaps["log_seats"] = np.log1p(snaps["seats_at_t0"])
        snaps = attach_horizon_outcomes(snaps, timeline, churn_spells, targets=(20,), as_of=as_of, date_col="t0")

    log(
        f"[3 cohorts] Cohort 5-9 (2021+, 60d held): {len(c59):,} clients | "
        f"client-level 12m->20+: {int(c59['y_20_12m'].sum())}/{int(c59['elig_12m'].sum())}, "
        f"24m->20+: {int(c59['y_20_24m'].sum())}/{int(c59['elig_24m'].sum())} | "
        f"90d snapshots: {len(snaps):,} rows ({snaps['shortcode'].nunique() if not snaps.empty else 0} clients)"
    )
    return c59, snaps


def build_current_active(
    master: pd.DataFrame,
    timeline: pd.DataFrame,
    eng_w: pd.DataFrame,
    dept_entered: pd.DataFrame,
    as_of: pd.Timestamp,
    log=print,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Current active clients as of `as_of`, with full Core + Enriched Size features ready for scoring."""
    act = master[master["current_seats"] > 0].copy().reset_index(drop=True)
    act["t0"] = as_of
    pit = point_in_time_features(act, timeline, eng_w, dept_entered, date_col="t0")
    act = pd.concat([act, pit], axis=1)
    act["seats_band_num"] = act["current_seats"].astype(float)
    act["seats_d60"] = act["current_seats"]
    act["age_years"] = ((as_of - act["start_date"]).dt.days / 365.25).clip(lower=0)
    act["log_seats"] = np.log1p(act["current_seats"])
    act["ever_5plus"] = act["first_held_5_date"].notna().astype(int)
    act["ever_20plus"] = act["first_held_20_date"].notna().astype(int)

    # Check whether each client has held its current band for >= 60 days
    sp_1_3 = held_band_spells(timeline, 1, 3, config.ENTRY_HOLD_DAYS, as_of)
    cur_1_3_held = set(sp_1_3.loc[sp_1_3["spell_end"] >= as_of, "shortcode"])
    sp_5_9 = held_band_spells(timeline, 5, 9, config.ENTRY_HOLD_DAYS, as_of)
    cur_5_9_held = set(sp_5_9.loc[sp_5_9["spell_end"] >= as_of, "shortcode"])
    cur_5_9_start = sp_5_9.loc[sp_5_9["spell_end"] >= as_of].groupby("shortcode")["spell_start"].max()

    act["held_60d_in_band"] = np.where(
        act["current_seats"].between(1, 3),
        act["shortcode"].isin(cur_1_3_held).astype(int),
        np.where(act["current_seats"].between(5, 9), act["shortcode"].isin(cur_5_9_held).astype(int), 0),
    )
    act["months_in_5_9"] = (
        ((as_of - pd.to_datetime(act["shortcode"].map(cur_5_9_start.to_dict()))).dt.days / config.MONTH_DAYS).round(1).fillna(0.0)
    )
    # Early-signal proxies for current 1-3 clients so they can be scored cleanly on 1-3 models
    act["added_seat_in_60d"] = (act["hires_60d"] > 0).astype(int)
    act["early_leaver_in_60d"] = (act["exits_60d"] > 0).astype(int)

    cur_1_3 = act[act["current_seats"].between(1, 3)].copy().reset_index(drop=True)
    cur_5_9 = act[act["current_seats"].between(5, 9)].copy().reset_index(drop=True)
    log(
        f"[3 cohorts] current active universe: {len(act):,} total | "
        f"1-3 seats: {len(cur_1_3):,} ({int(cur_1_3['held_60d_in_band'].sum()):,} held>=60d) | "
        f"5-9 seats: {len(cur_5_9):,} ({int(cur_5_9['held_60d_in_band'].sum()):,} held>=60d)"
    )
    return act, cur_1_3, cur_5_9


# ================================================================ Orchestrator
def run(enriched: dict, log=print) -> dict:
    as_of = enriched["as_of"]
    timeline = build_timeline(enriched["engagement"], as_of, log=log)
    churn_spells = build_churn_spells(timeline, as_of)
    master, eng_w, dept_entered = build_client_master(
        enriched["engagement"], timeline, enriched["mystaff"], enriched["growth_opp"], as_of, log=log
    )
    cohort_1_3 = build_cohort_1_3(master, timeline, eng_w, dept_entered, churn_spells, as_of, log=log)
    cohort_5_9_clients, cohort_5_9_snaps = build_cohort_5_9(
        master, timeline, eng_w, dept_entered, churn_spells, as_of, log=log
    )
    current_all, current_1_3, current_5_9 = build_current_active(
        master, timeline, eng_w, dept_entered, as_of, log=log
    )

    qa = list(enriched["qa"])
    qa.extend([
        {"step": "Cohort 1-3 start (2021+, 60d held)", "rows": int(len(cohort_1_3)), "note": "1-3 seats at d30 & d60, never >=4 in d0..60"},
        {"step": "Cohort 5-9 clients (2021+, 60d held)", "rows": int(len(cohort_5_9_clients)), "note": "First 60d spell in 5-9, never 20+ before"},
        {"step": "Cohort 5-9 snapshots (90d step)", "rows": int(len(cohort_5_9_snaps)), "note": "Used for 5-9 -> 20+ propensity model"},
        {"step": "Current active 1-3 seat clients", "rows": int(len(current_1_3)), "note": f"As of {as_of.date()}"},
        {"step": "Current active 5-9 seat clients", "rows": int(len(current_5_9)), "note": f"As of {as_of.date()}"},
    ])

    return {
        "timeline": timeline,
        "churn_spells": churn_spells,
        "master": master,
        "eng_w": eng_w,
        "dept_entered": dept_entered,
        "cohort_1_3": cohort_1_3,
        "cohort_5_9_clients": cohort_5_9_clients,
        "cohort_5_9_snaps": cohort_5_9_snaps,
        "current_all": current_all,
        "current_1_3": current_1_3,
        "current_5_9": current_5_9,
        "qa": qa,
        "meta": enriched["meta"],
        "as_of": as_of,
    }
