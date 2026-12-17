"""Step 1: Load raw files (with outside-repo pickle cache), clean engagements, verify MyStaff alignment.

Returns:
    dict with keys:
        engagement   cleaned external client engagements (one row per placement)
        mystaff      one row per Shortcode with verified aligned Industry + fresh Custom_Division / Office / Active
        growth_opp   raw AMER + APAC growth opportunity rows
        qa           list of {"step": str, "rows": int, "note": str} reconciliation records
        meta         extract dates, file names, alignment audit results
"""
from __future__ import annotations

import pickle
import re
from pathlib import Path

import openpyxl
import pandas as pd

import config


# ================================================================ Type helpers
def clean_id(s: pd.Series) -> pd.Series:
    """Trimmed uppercase-safe text ID; blanks -> NA; '12345.0' -> '12345'."""
    out = s.astype("string").str.strip().replace({"": pd.NA, "-": pd.NA, "nan": pd.NA, "None": pd.NA})
    return out.str.replace(r"\.0+$", "", regex=True)


def clean_shortcode(s: pd.Series) -> pd.Series:
    return clean_id(s).str.upper()


def clean_text(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().replace({"": pd.NA, "-": pd.NA, "nan": pd.NA, "None": pd.NA})


def clean_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, errors="coerce").dt.normalize().astype("datetime64[ns]")


# ================================================================ Cached Excel loading
def _excel_columns(path: Path, sheet: str | int) -> list[str]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if isinstance(sheet, str) else wb.worksheets[sheet]
    row0 = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    wb.close()
    return [str(c) for c in row0 if c is not None]


def load_excel_cached(
    cache_key: str,
    path: Path,
    sheet: str | int = 0,
    desired_cols: list[str] | None = None,
    cache_dir: Path | None = None,
) -> pd.DataFrame:
    """Load an Excel sheet as strings with mtime+size pickle caching outside the repo."""
    if not path.exists():
        raise FileNotFoundError(f"Raw file not found: {path}")
    st = path.stat()
    stamp = (str(path.resolve()), st.st_mtime, st.st_size, sheet, tuple(desired_cols or ()))
    cdir = config.CACHE_DIR if cache_dir is None else cache_dir
    cache_path = cdir / f"{cache_key}.pkl" if cdir else None
    if cache_path and cache_path.exists():
        try:
            saved = pickle.loads(cache_path.read_bytes())
            if saved.get("stamp") == stamp:
                return saved["df"]
        except Exception:
            pass

    if desired_cols is not None:
        want_set = set(desired_cols)
        # Use a callable so duplicate Excel headers (e.g. duplicate 'CRM Company ID' in MyStaff) don't break usecols
        df = pd.read_excel(
            path,
            sheet_name=sheet,
            usecols=lambda c: str(c) in want_set or str(c).split(".")[0] in want_set,
            dtype=str,
        )
    else:
        df = pd.read_excel(path, sheet_name=sheet, dtype=str)

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(pickle.dumps({"stamp": stamp, "df": df}))
    return df


# ================================================================ Industry alignment guard
ALIGNMENT_RULES = [
    ("Accounting", r"account|tax|cpa|bookkeep", r"account"),
    ("Real Estate", r"realty|real estate|property", r"real estate|property"),
    ("Legal", r"\blaw\b|legal|attorney|solicitor", r"legal|law"),
]


def check_industry_alignment(
    df: pd.DataFrame,
    name_col: str = "Client",
    industry_col: str = "Industry Hubspot",
    min_share: float = config.INDUSTRY_ALIGNMENT_MIN_SHARE,
) -> dict:
    """Detect row-shifted Industry columns using client-name sanity heuristics (Client Propensity §3.2)."""
    if name_col not in df.columns or industry_col not in df.columns:
        return {"passed": False, "mean_share": 0.0, "checks": {}, "reason": "missing columns"}
    nm = df[name_col].fillna("").astype(str).str.lower()
    ind = df[industry_col].fillna("").astype(str).str.lower()
    checks = {}
    shares = []
    for label, name_pat, ind_pat in ALIGNMENT_RULES:
        sub = df[nm.str.contains(name_pat, regex=True)]
        if len(sub) == 0:
            checks[label] = {"n": 0, "match_share": None}
            continue
        sh = float(ind.loc[sub.index].str.contains(ind_pat, regex=True).mean())
        checks[label] = {"n": int(len(sub)), "match_share": round(sh, 3)}
        shares.append(sh)
    mean_share = float(sum(shares) / len(shares)) if shares else 0.0
    return {
        "passed": bool(shares and mean_share >= min_share),
        "mean_share": round(mean_share, 3),
        "checks": checks,
    }


# ================================================================ Cleaning functions
def format_mystaff(
    raw_primary: pd.DataFrame,
    raw_industry_fallback: pd.DataFrame | None = None,
    log=print,
) -> tuple[pd.DataFrame, dict]:
    """Clean MyStaff (one row per unique Shortcode) and enforce verified aligned Industry columns."""
    df = raw_primary.copy()
    # Coalesce duplicate CRM Company ID columns if Excel had repeated headers
    crm_cols = [c for c in df.columns if c == "CRM Company ID" or c.startswith("CRM Company ID.")]
    if crm_cols:
        crm = clean_id(df[crm_cols[0]])
        for extra in crm_cols[1:]:
            crm = crm.fillna(clean_id(df[extra]))
        df["crm_company_id"] = crm
        df = df.drop(columns=[c for c in crm_cols if c != "CRM Company ID"])
    else:
        df["crm_company_id"] = pd.Series(pd.NA, index=df.index, dtype="string")

    df["shortcode"] = clean_shortcode(df["Shortcode"])
    df = df[df["shortcode"].notna()].copy()
    n_dupes = int(df["shortcode"].duplicated().sum())
    if n_dupes:
        df = df.drop_duplicates("shortcode", keep="first")
    df = df.reset_index(drop=True)

    df["client_name"] = clean_text(df["Client"]) if "Client" in df.columns else pd.NA
    df["active_flag"] = clean_text(df["Active"]) if "Active" in df.columns else pd.NA
    df["internal_flag"] = (
        clean_text(df["Internal (Yes / No)"]).str.lower().eq("yes").fillna(False).astype(bool)
        if "Internal (Yes / No)" in df.columns
        else False
    )
    df["custom_division_raw"] = (
        clean_text(df["Custom_Division (Hubspot)"]) if "Custom_Division (Hubspot)" in df.columns else pd.NA
    )
    df["office_country"] = (
        clean_text(df["Office Address Country"]) if "Office Address Country" in df.columns else pd.NA
    )
    df["office_state"] = (
        clean_text(df["Office Address State"]) if "Office Address State" in df.columns else pd.NA
    )
    df["mystaff_total_staff"] = (
        pd.to_numeric(df["Total Staff"], errors="coerce") if "Total Staff" in df.columns else pd.NA
    )

    # Check primary MyStaff industry alignment
    primary_audit = check_industry_alignment(df, name_col="client_name", industry_col="Industry Hubspot")
    industry_source_used = "primary"
    fallback_audit = None

    if not primary_audit["passed"]:
        log(
            f"[1 load] WARNING: Primary MyStaff Industry Hubspot failed alignment guard "
            f"(mean={primary_audit['mean_share']:.0%}, checks={primary_audit['checks']})"
        )
        if raw_industry_fallback is not None:
            fb = raw_industry_fallback.copy()
            fb["shortcode"] = clean_shortcode(fb["Shortcode"])
            fb = fb[fb["shortcode"].notna()].drop_duplicates("shortcode", keep="first")
            fb["client_name"] = clean_text(fb["Client"]) if "Client" in fb.columns else pd.NA
            fallback_audit = check_industry_alignment(fb, name_col="client_name", industry_col="Industry Hubspot")
            if not fallback_audit["passed"]:
                raise ValueError(
                    f"Fallback MyStaff industry also failed alignment guard: {fallback_audit}"
                )
            fb_map = fb.set_index("shortcode")[["Industry Hubspot", "Industry Roll Up"]]
            df["Industry Hubspot"] = df["shortcode"].map(fb_map["Industry Hubspot"])
            df["Industry Roll Up"] = df["shortcode"].map(fb_map["Industry Roll Up"])
            industry_source_used = "fallback_10052026"
            matched_n = int(df["shortcode"].isin(fb_map.index).sum())
            log(
                f"[1 load] Replaced corrupted Industry columns with verified fallback "
                f"(mean={fallback_audit['mean_share']:.0%}, matched {matched_n:,}/{len(df):,} MyStaff clients)"
            )
        else:
            log("[1 load] CAUTION: No fallback MyStaff provided; keeping primary industry columns.")
    else:
        log(f"[1 load] Primary MyStaff Industry Hubspot passed alignment guard ({primary_audit['mean_share']:.0%})")

    audit = {
        "mystaff_rows": int(len(df)),
        "mystaff_dupes_dropped": n_dupes,
        "industry_source_used": industry_source_used,
        "primary_alignment": primary_audit,
        "fallback_alignment": fallback_audit,
    }
    return df, audit


def clean_engagement(
    raw: pd.DataFrame,
    mystaff: pd.DataFrame,
    as_of: pd.Timestamp,
    log=print,
) -> tuple[pd.DataFrame, list[dict]]:
    """Clean engagement placements (combining client_growth_5plus.ipynb Step 2 + Client Propensity rules)."""
    qa: list[dict] = []

    def rec(label: str, n: int, note: str = ""):
        qa.append({"step": label, "rows": int(n), "note": note})

    rec("Source engagement rows", len(raw))
    df = raw.copy()
    df["engagement_id"] = clean_id(df["Engagement ID"])
    df["csid"] = clean_id(df["CSID"])
    df["shortcode"] = clean_shortcode(df["Shortcode"])
    df["client_name_eng"] = clean_text(df["Client Name"])
    df["status"] = clean_text(df["Engagement Status"]).str.lower()
    df["category"] = clean_text(df["Category"])
    df["start"] = clean_date(df["Engagement Date"])
    df["end"] = clean_date(df["Disengagement Date"])

    # 1. Duplicate Engagement ID
    drop = df["engagement_id"].notna() & df["engagement_id"].duplicated(keep="first")
    rec("Dropped: duplicate Engagement ID (first kept)", drop.sum())
    df = df[~drop]

    # 2. Blank shortcode
    drop = df["shortcode"].isna()
    rec("Dropped: blank shortcode", drop.sum())
    df = df[~drop]

    # 3. Internal / test accounts (name, CS* shortcode, MyStaff Internal=Yes, Hub share >= 50%)
    internal_re = re.compile(config.INTERNAL_NAME_PATTERN, re.I)
    ms_internal = set(mystaff.loc[mystaff["internal_flag"], "shortcode"])
    hub_share = df["category"].fillna("").str.strip().eq("Hub").groupby(df["shortcode"]).mean()
    hub_accounts = set(hub_share[hub_share >= config.HUB_SHARE_EXCLUDE].index)

    internal = (
        df["shortcode"].str.startswith("CS")
        | df["shortcode"].isin(config.NON_CLIENT_SHORTCODES)
        | df["client_name_eng"].fillna("").str.contains(internal_re)
        | df["shortcode"].isin(ms_internal)
        | df["shortcode"].isin(hub_accounts)
    )
    rec(
        "Dropped: internal, Hub (>=50%), or test/QA accounts",
        internal.sum(),
        note=f"CS*/non-client + Internal=Yes ({len(ms_internal)}) + Hub accounts ({len(hub_accounts)})",
    )
    df = df[~internal]

    # 4. Bench engagements
    drop = df["status"].eq("bench").fillna(False)
    rec('Dropped: engagement status "bench"', drop.sum())
    df = df[~drop]

    # 5. Missing engagement date
    drop = df["start"].isna()
    rec("Dropped: missing Engagement Date", drop.sum())
    df = df[~drop]

    # 6. Disengagement before engagement, or zero-day no-show placement (start == end)
    drop = df["end"].notna() & (df["end"] < df["start"])
    rec("Dropped: Disengagement Date before Engagement Date", drop.sum())
    df = df[~drop]

    drop = df["end"].notna() & (df["end"] == df["start"])
    rec("Dropped: zero-day placement (start == end, mostly Cancelled Employment)", drop.sum())
    df = df[~drop]

    # 7. Status 'disengage' with no disengagement date
    drop = df["status"].eq("disengage").fillna(False) & df["end"].isna()
    rec('Dropped: status "disengage" without Disengagement Date', drop.sum())
    df = df[~drop]

    # 8. Future starts (after as_of)
    drop = df["start"] > as_of
    rec(f"Dropped: future starts (after {as_of.date()})", drop.sum())
    df = df[~drop]

    # Active flag: end is blank or >= as_of
    df["is_active"] = df["end"].isna() | (df["end"] >= as_of)
    rec(
        "Clean external client engagements",
        len(df),
        note=f"{df['shortcode'].nunique():,} unique external clients",
    )

    log(
        f"[1 load] engagements {len(raw):,} -> {len(df):,} clean external placements "
        f"({df['shortcode'].nunique():,} clients, {df['start'].min():%Y-%m-%d} to {df['start'].max():%Y-%m-%d})"
    )
    return df.reset_index(drop=True), qa


def load_growth_opportunity(data_dir: Path, log=print) -> tuple[pd.DataFrame, list[str]]:
    """Load AMER / APAC growth-opportunity research workbooks (.xlsx)."""
    files = sorted(data_dir.glob(config.GROWTH_OPP_GLOB))
    if not files:
        log(f"[1 load] WARNING: no {config.GROWTH_OPP_GLOB} files found in {data_dir}")
        return pd.DataFrame(), []
    frames = []
    names = []
    for f in files:
        region_tag = f.name.split("-")[0].upper()
        d = load_excel_cached(f"growth_opp_{region_tag}", f, sheet=0)
        d["_source_file"] = f.name
        d["_file_region"] = region_tag
        frames.append(d)
        names.append(f.name)
    raw = pd.concat(frames, ignore_index=True)
    raw["shortcode"] = clean_shortcode(raw["Client shortcode"])
    raw = raw[raw["shortcode"].notna()].drop_duplicates("shortcode", keep="first").reset_index(drop=True)
    log(f"[1 load] growth opportunity: {len(raw):,} unique clients from {len(files)} files ({', '.join(names)})")
    return raw, names


# ================================================================ Orchestrator
def run(as_of: pd.Timestamp | None = None, log=print) -> dict:
    today = config.as_of() if as_of is None else pd.Timestamp(as_of).normalize()

    eng_path = config.DATA_DIR / config.ENGAGEMENT_FILE
    ms_path = config.DATA_DIR / config.MYSTAFF_FILE

    raw_eng = load_excel_cached("engagement_12092026", eng_path, config.ENGAGEMENT_SHEET, config.ENGAGEMENT_COLS)
    raw_ms = load_excel_cached("mystaff_12142026", ms_path, config.MYSTAFF_SHEET, config.MYSTAFF_DESIRED_COLS)

    raw_fb = None
    if config.USE_INDUSTRY_FALLBACK and config.INDUSTRY_FALLBACK_FILE.exists():
        raw_fb = load_excel_cached(
            "mystaff_industry_fallback_10052026",
            config.INDUSTRY_FALLBACK_FILE,
            config.INDUSTRY_FALLBACK_SHEET,
            ["Shortcode", "Client", "Industry Hubspot", "Industry Roll Up"],
        )

    mystaff, ms_audit = format_mystaff(raw_ms, raw_fb, log=log)
    engagement, qa = clean_engagement(raw_eng, mystaff, today, log=log)
    growth_opp, go_files = load_growth_opportunity(config.DATA_DIR, log=log)

    qa.append({
        "step": "MyStaff accounts loaded",
        "rows": int(len(mystaff)),
        "note": f"Industry source: {ms_audit['industry_source_used']}",
    })
    qa.append({
        "step": "Growth Opportunity researched clients",
        "rows": int(len(growth_opp)),
        "note": ", ".join(go_files),
    })

    meta = {
        "as_of": today.strftime("%Y-%m-%d"),
        "model_version": config.MODEL_VERSION,
        "source_files": {
            "engagement": config.ENGAGEMENT_FILE,
            "mystaff": config.MYSTAFF_FILE,
            "industry_fallback": config.INDUSTRY_FALLBACK_FILE.name if ms_audit["industry_source_used"] != "primary" else None,
            "growth_opportunity": go_files,
        },
        "extract_dates": config.EXTRACT_SOURCE_DATES,
        "mystaff_audit": ms_audit,
    }
    return {
        "engagement": engagement,
        "mystaff": mystaff,
        "growth_opp": growth_opp,
        "qa": qa,
        "meta": meta,
        "as_of": today,
    }
