"""Small helpers shared by the grading steps."""

import math
import re

import pandas as pd

from cloudstaff_dev.common.industry import INDUSTRY_GROUPS

from .rules import BAND_EDGES


# ---------------------------------------------------------------- helpers
def domain(u):
    if not isinstance(u, str) or not u.strip():
        return ""
    u = re.sub(r"^[a-z]+://", "", u.strip().lower())
    return re.sub(r"^www\.", "", u.split("/")[0].split("?")[0].split(":")[0])


_norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower().replace("&", "and"))   # 'nonprofit' = 'Non-Profit', '&' = 'and'
_INDUSTRY = {_norm(v): g for g, vs in INDUSTRY_GROUPS.items() for v in vs}


def industry_group(raw_industry, aliases=None):
    """Map a source industry name to one of Cloudstaff's 18 industry groups.
    Checks optional list-specific aliases first, then Cloudstaff's taxonomy (normalised)."""
    if not isinstance(raw_industry, str) or not raw_industry.strip():
        return None
    if aliases:
        hit = aliases.get(raw_industry.strip().lower())
        if hit:
            return hit
    return _INDUSTRY.get(_norm(raw_industry))


def series_to_account_id(s, lst):
    """Vectorised conversion of scraper company_id Series -> grading account_id Series for the current list."""
    return lst.account_prefix + s.astype(str).str.replace(f"^{re.escape(lst.id_prefix)}", "", regex=True)


def band(n):
    return None if pd.isna(n) or n <= 0 else next(lbl for hi, lbl in BAND_EDGES if n <= hi)


def blank(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or v == ""


def jsonable(v):
    if blank(v) or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.strftime("%Y-%m-%d")
    if hasattr(v, "item"):
        return v.item()
    return v
