"""Step 2: Enrich engagements and clients with canonical taxonomies and parsed company size.

- Industry: 18 groups / 6 sectors via cloudstaff_dev.common.industry.classify_frame
- Region / Country / Macro-region (APAC vs AMER/EMEA)
- Custom_Division (Hubspot) from MyStaff (cleaned + model-level grouping)
- JP Title & JP Category cleanup/backfill via cloudstaff_dev.common.jp_titles.backfill_jp
- Researched Employees / Revenue (USD) / Strategic Tier from AMER & APAC Growth Opportunity workbooks
  (using the exact parsing rules from Client Propensity/client_size.py)
"""
from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd

from cloudstaff_dev.common.industry import INDUSTRY_SECTOR, classify_frame
from cloudstaff_dev.common.jp_titles import backfill_jp

import config

# ================================================================ Region / Country (matches Client Propensity)
COUNTRY_CODE = {
    "australia": "AU",
    "united states of america": "US",
    "united states": "US",
    "usa": "US",
    "united kingdom of great britain and northern ireland": "UK",
    "united kingdom": "UK",
    "jersey": "UK",
    "new zealand": "NZ",
    "canada": "CA",
    "singapore": "SG",
    "hong kong": "HK",
    "ireland": "IE",
    "united arab emirates": "AE",
    "philippines": "PH",
}
AU_STATE = {
    "new south wales": "NSW",
    "nsw": "NSW",
    "victoria": "VIC",
    "vic": "VIC",
    "queensland": "QLD",
    "qld": "QLD",
    "south australia": "SA",
    "sa": "SA",
    "western australia": "WA",
    "wa": "WA",
    "australian capital territory": "ACT",
    "act": "ACT",
    "tasmania": "TAS",
    "tas": "TAS",
    "northern territory": "NT",
    "nt": "NT",
}
REGION_COUNTRY = {
    "US": "United States",
    "UK": "United Kingdom",
    "NZ": "New Zealand",
    "CA": "Canada",
}
COUNTRY_FULL = {
    "AU": "Australia",
    "US": "United States",
    "UK": "United Kingdom",
    "NZ": "New Zealand",
    "CA": "Canada",
    "SG": "Singapore",
    "HK": "Hong Kong",
    "IE": "Ireland",
    "AE": "United Arab Emirates",
    "PH": "Philippines",
}


def region_code(country, state) -> str | None:
    if pd.isna(country) or str(country).strip() in ("", "-", "0"):
        return None
    c = COUNTRY_CODE.get(str(country).strip().lower(), "Other")
    if c == "AU":
        s = AU_STATE.get(str(state).strip().lower()) if pd.notna(state) else None
        return f"AU-{s}" if s else "AU"
    return c


def region_to_country(region) -> str:
    if pd.isna(region):
        return "Unknown"
    r = str(region)
    return "Australia" if r.startswith("AU") else REGION_COUNTRY.get(r, "Other")


def region_to_macro(region) -> str:
    if pd.isna(region):
        return "Other/Unknown"
    r = str(region)
    code = "AU" if r.startswith("AU") else r
    full = COUNTRY_FULL.get(code)
    if full in config.APAC_COUNTRIES:
        return "APAC"
    if full in config.AMER_EMEA_COUNTRIES:
        return "AMER/EMEA"
    return "Other/Unknown"


# ================================================================ Company Size Parser (from Client Propensity/client_size.py)
FX_TO_USD = {
    "USD": 1.0,
    "AUD": 0.65,
    "NZD": 0.59,
    "CAD": 0.72,
    "GBP": 1.27,
    "EUR": 1.08,
    "SGD": 0.75,
    "HKD": 0.128,
    "CHF": 1.13,
    "JPY": 0.0067,
    "PHP": 0.017,
    "INR": 0.012,
}
DOLLAR_BY_COUNTRY = {"AU": "AUD", "NZ": "NZD", "CA": "CAD", "SG": "SGD", "HK": "HKD"}
BAND_EDGES = [
    (10, "1-10"),
    (50, "11-50"),
    (200, "51-200"),
    (500, "201-500"),
    (1000, "501-1,000"),
    (5000, "1,001-5,000"),
    (10000, "5,001-10,000"),
    (math.inf, "10,001+"),
]
REVENUE_EDGES = [
    (1e6, "<$1M"),
    (5e6, "$1M-5M"),
    (10e6, "$5M-10M"),
    (25e6, "$10M-25M"),
    (50e6, "$25M-50M"),
    (100e6, "$50M-100M"),
    (250e6, "$100M-250M"),
    (500e6, "$250M-500M"),
    (1e9, "$500M-1B"),
    (math.inf, "$1B+"),
]

DASH = r"\s*(?:-|–|—|to)\s*"
NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
CUR = r"(?:USD|AUD|NZD|CAD|GBP|EUR|SGD|HKD|CHF|JPY|PHP|INR|US\$|A\$|AU\$|NZ\$|C\$|CA\$|S\$|HK\$|\$|£|€|¥)"
UNIT = r"(?:k|thousand|m|mn|mm|million|b|bn|billion)(?![a-z])"
MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
CUR_CODE = {
    "US$": "USD",
    "A$": "AUD",
    "AU$": "AUD",
    "NZ$": "NZD",
    "C$": "CAD",
    "CA$": "CAD",
    "S$": "SGD",
    "HK$": "HKD",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
}
MONEY = re.compile(rf"(?P<cur>{CUR})?\s*~?\s*\$?\s*(?P<num>{NUM})\s*(?P<unit>{UNIT})?(?P<plus>\+)?", re.I)
COUNT = re.compile(rf"(?P<num>{NUM})(?P<plus>\+)?", re.I)
BELOW = re.compile(r"(?:<|under|sub-?|less than|up to|below)\s*$", re.I)
ABOVE = re.compile(r"(?:>|over|more than|above)\s*$", re.I)
YEAR = re.compile(r"\b(?:FY)?(20[12]\d)\b")
NOT_REVENUE = re.compile(
    r"transact|sales value|property sales|\bGCV\b|\bGCI\b|gross written|cumulative|portfolio|assets under|\bAUM\b|funds under",
    re.I,
)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _currency_in(text: str) -> str | None:
    m = re.search(
        r"\b(USD|AUD|NZD|CAD|GBP|EUR|SGD|HKD|CHF|JPY|PHP|INR)\b|(US\$|AU?\$|NZ\$|CA?\$|S\$|HK\$|£|€|¥)",
        text,
    )
    if not m:
        return None
    return m.group(1) or CUR_CODE.get(m.group(2), CUR_CODE.get(m.group(2).replace("AU$", "A$")))


def parse_money(text: str):
    hits = [m for m in MONEY.finditer(text) if m.group("cur") or m.group("unit")]
    for m in hits:
        if not m.group("unit") and _num(m.group("num")) < 1000:
            nxt = re.match(rf"{DASH}<?\s*{MONEY.pattern}", text[m.end():], re.I)
            if not (nxt and nxt.group("unit")):
                continue
        cur = m.group("cur")
        lo = _num(m.group("num"))
        unit = (m.group("unit") or "").lower()
        hi, span_end = None, m.end()
        nxt = re.match(
            rf"{DASH}<?\s*(?P<cur2>{CUR})?\s*~?\s*\$?\s*(?P<num2>{NUM})\s*(?P<unit2>{UNIT})?",
            text[m.end():],
            re.I,
        )
        if nxt and not YEAR.fullmatch(nxt.group("num2")):
            hi = _num(nxt.group("num2"))
            unit2 = (nxt.group("unit2") or unit).lower()
            unit = unit or unit2
            hi *= MULT.get(unit2, 1)
            cur = cur or nxt.group("cur2")
            span_end = m.end() + nxt.end()
        lo *= MULT.get(unit, 1)
        if hi is not None and BELOW.search(text[: m.start()]):
            lo = 0.0
        if hi is None and m.group("plus"):
            hi = math.inf
        elif hi is None:
            before = text[: m.start()]
            if BELOW.search(before):
                lo, hi = 0.0, lo
            elif ABOVE.search(before):
                hi = math.inf
            else:
                hi = lo
        if lo == 0 and hi == 0:
            continue
        if not cur or cur == "$":
            cur = _currency_in(text) or cur
        return lo, hi, cur, text[m.start():span_end].strip()
    return None


def parse_count(text: str):
    for m in COUNT.finditer(text):
        n = _num(m.group("num"))
        tail = text[m.end(): m.end() + 12]
        if (
            YEAR.fullmatch(m.group("num"))
            or re.match(r"\s*(?:%|years?|offices?|locations?|clients?|seats?)", tail, re.I)
            or text[max(0, m.start() - 2): m.start()].upper().endswith("FY")
        ):
            continue
        nxt = re.match(rf"{DASH}(?P<n2>{NUM})(?P<plus2>\+)?", text[m.end():], re.I)
        before = text[: m.start()]
        if nxt and not YEAR.fullmatch(nxt.group("n2")):
            return n, _num(nxt.group("n2")), text[m.start(): m.end() + nxt.end()].strip()
        if m.group("plus") or ABOVE.search(before):
            return n, math.inf, m.group(0)
        if BELOW.search(before):
            return 0.0, n, m.group(0)
        return n, n, m.group(0)
    return None


def _point(lo: float, hi: float) -> float:
    if hi == math.inf:
        return lo
    if lo <= 0:
        return hi / 2.0
    return math.sqrt(lo * hi)


def _band(v, edges):
    if v is None or pd.isna(v):
        return None
    return next(lbl for edge, lbl in edges if v <= edge)


def _band_order(v, edges):
    lbl = _band(v, edges)
    return None if lbl is None else [b for _, b in edges].index(lbl) + 1


def _clean_strategic_tier(raw: str | None) -> str:
    if not raw or pd.isna(raw):
        return "Unknown"
    t = str(raw).strip().lower()
    if any(k in t for k in ["enterprise", "large", "multinational", "asx", "public", "listed", "global"]):
        return "Enterprise / Large"
    if any(k in t for k in ["mid-market", "mid market", "midsize", "mid-size", "middle market", "established", "scaling"]):
        return "Mid-Market"
    if any(k in t for k in ["growth", "high-growth", "scale-up", "scaleup", "vc-backed", "series"]):
        return "Growth / Scale-up"
    if any(k in t for k in ["smb", "sme", "small", "boutique", "micro", "startup", "start-up", "solo"]):
        return "SMB / Boutique"
    return "Other"


def parse_growth_opportunity(raw: pd.DataFrame, log=print) -> pd.DataFrame:
    """Parse Employees, Revenue (USD), and Strategic Tier from AMER/APAC growth-opportunity workbooks."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["shortcode"])

    records = []
    for r in raw.to_dict("records"):
        sc = str(r["shortcode"]).strip().upper()
        hq = str(r.get("Offices") or "").split(",")[0].strip().upper()

        rev_text = r.get("Revenue")
        rev_text = rev_text.strip() if isinstance(rev_text, str) and rev_text.strip() else None
        rev_pt = None
        if rev_text and not NOT_REVENUE.search(rev_text):
            got = parse_money(rev_text)
            if got:
                lo, hi, cur, _ = got
                cur = CUR_CODE.get(cur, cur).upper() if cur and cur != "$" else None
                cur = cur or DOLLAR_BY_COUNTRY.get(hq, "USD")
                fx = FX_TO_USD.get(cur)
                if fx is not None:
                    pt = _point(lo, hi)
                    rev_pt = pt * fx if pt != math.inf else None

        emp_text = r.get("Employees")
        emp_text = emp_text.strip() if isinstance(emp_text, str) and emp_text.strip() else None
        emp_pt = None
        if emp_text:
            got = parse_count(emp_text)
            if got and got[1] != 0:
                emp_pt = round(_point(got[0], got[1]))

        records.append({
            "shortcode": sc,
            "go_file_region": r.get("_file_region"),
            "go_hq": hq or None,
            "go_conservative_add": r.get("Conservative: seats to add"),
            "go_optimistic_add": r.get("Optimistic: seats to add"),
            "go_aggressive_add": r.get("Aggressive: seats to add"),
            "strategic_tier_raw": r.get("Strategic tier"),
            "strategic_tier_clean": _clean_strategic_tier(r.get("Strategic tier")),
            "employees_raw": emp_text,
            "employees_parsed": emp_pt,
            "revenue_raw": rev_text,
            "revenue_usd": rev_pt,
            "revenue_band": _band(rev_pt, REVENUE_EDGES) or "Unknown",
            "revenue_band_order": _band_order(rev_pt, REVENUE_EDGES),
        })

    out = pd.DataFrame(records)
    log(
        f"[2 enrich] growth opportunity parsed: {len(out):,} clients | "
        f"employees={out['employees_parsed'].notna().sum():,} ({out['employees_parsed'].notna().mean():.0%}) | "
        f"revenue_usd={out['revenue_usd'].notna().sum():,} ({out['revenue_usd'].notna().mean():.0%})"
    )
    return out


# ================================================================ Engagement JP Category / Title enrichment
def enrich_engagement_roles(engagement: pd.DataFrame, log=print) -> tuple[pd.DataFrame, dict]:
    """Normalize JP Titles and JP Categories using cloudstaff_dev.common.jp_titles.backfill_jp."""
    df = engagement.copy()

    # Clean '-' placeholders and strip 'JP-NN ' prefixes before backfill_jp
    def _clean_jp_field(s: pd.Series) -> pd.Series:
        out = s.astype("string").str.strip().replace({"": pd.NA, "-": pd.NA, "nan": pd.NA, "None": pd.NA})
        return out

    df["_des_clean"] = _clean_jp_field(df["Designation (Current SC 12092026)"]) if "Designation (Current SC 12092026)" in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")
    df["_title_clean"] = _clean_jp_field(df["JP Title (All)"]) if "JP Title (All)" in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")
    raw_cat = _clean_jp_field(df["JP Category (All)"]) if "JP Category (All)" in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")
    # Strip leading 'JP-38 ' numeric prefix and treat Unmapped/Unknown as NA
    raw_cat = raw_cat.str.replace(config.JP_PREFIX_PATTERN, "", regex=True).str.strip()
    raw_cat = raw_cat.replace({"Unmapped": pd.NA, "Unknown": pd.NA, "No Category": pd.NA, "": pd.NA})
    raw_cat = raw_cat.replace(config.JP_CATEGORY_MAP)
    df["_cat_clean"] = raw_cat

    filled, jp_reports = backfill_jp(
        df,
        des_col="_des_clean",
        title_col="_title_clean",
        cat_col="_cat_clean",
        min_support=2,
        keep_source_cols=True,
    )

    df["jp_title_base"] = filled["JP Title Base (Filled)"].astype("string")
    df["role_group"] = filled["JP Category (Filled)"].replace(config.JP_CATEGORY_MAP).astype("string")
    df["title_source"] = filled["title_source"].astype("string")
    df["category_source"] = filled["category_source"].astype("string")
    df["top_division"] = (
        _clean_jp_field(df["Top Division"]).fillna("Unknown") if "Top Division" in df.columns else "Unknown"
    )

    df = df.drop(columns=["_des_clean", "_title_clean", "_cat_clean"])

    log(
        f"[2 enrich] JP enrichment: role_group filled {df['role_group'].notna().mean():.1%} "
        f"({df['role_group'].nunique()} categories) | jp_title_base filled {df['jp_title_base'].notna().mean():.1%} "
        f"({df['jp_title_base'].nunique()} title bases)"
    )
    return df, jp_reports


# ================================================================ Client firmographics enrichment
def enrich_mystaff(mystaff: pd.DataFrame, log=print) -> pd.DataFrame:
    """Add canonical 18-group Industry / 6 Sectors, Region / Country / Macro-Region, and Custom_Division."""
    df = classify_frame(mystaff, hubspot_col="Industry Hubspot", rollup_col="Industry Roll Up", prefix="industry")
    df["industry_group"] = df["industry_group"].astype("string").fillna("Unknown")
    df["industry_sector"] = df["industry_sector"].astype("string").fillna("Unknown")

    df["region"] = pd.Series(
        [region_code(c, s) for c, s in zip(df["office_country"], df["office_state"])],
        index=df.index,
        dtype="string",
    )
    df["country"] = df["region"].map(region_to_country).astype(str)
    df["macro_region"] = df["region"].map(region_to_macro).astype(str)

    # Custom_Division (Hubspot): clean uppercase code, blank -> 'Unknown'
    df["custom_division"] = (
        df["custom_division_raw"]
        .astype("string")
        .str.strip()
        .replace({"": pd.NA, "-": pd.NA})
        .fillna("Unknown")
    )

    log(
        f"[2 enrich] MyStaff enriched: {len(df):,} accounts | "
        f"known industry {(df['industry_group'] != 'Unknown').mean():.1%} | "
        f"known custom_division {(df['custom_division'] != 'Unknown').mean():.1%} "
        f"({df['custom_division'].nunique()} unique) | "
        f"macro_region={df['macro_region'].value_counts().to_dict()}"
    )
    return df


def industry_fit_map(industry_groups: pd.Series) -> dict[str, str]:
    """Map industry groups with < INDUSTRY_SECTOR_FALLBACK_N clients to their parent sector for modeling."""
    counts = pd.Series(industry_groups).value_counts()
    out = {
        g: (g if counts.get(g, 0) >= config.INDUSTRY_SECTOR_FALLBACK_N else INDUSTRY_SECTOR[g])
        for g in INDUSTRY_SECTOR
    }
    out["Unknown"] = "Unknown"
    return out


# ================================================================ Orchestrator
def run(loaded: dict, log=print) -> dict:
    engagement, jp_reports = enrich_engagement_roles(loaded["engagement"], log=log)
    mystaff = enrich_mystaff(loaded["mystaff"], log=log)
    growth_opp = parse_growth_opportunity(loaded["growth_opp"], log=log)
    return {
        "engagement": engagement,
        "mystaff": mystaff,
        "growth_opp": growth_opp,
        "jp_reports": jp_reports,
        "qa": list(loaded["qa"]),
        "meta": dict(loaded["meta"]),
        "as_of": loaded["as_of"],
    }
