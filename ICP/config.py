"""Settings for the ICP (Ideal Customer Profile) Analytics pipeline.

Change settings here, not in the step files. Every step imports from this module.
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from cloudstaff_dev.common import paths as _paths

# ============================================================ Paths
PROJECT_DIR = Path(__file__).resolve().parent

# Raw files and named client outputs stay OUTSIDE the git repo.
DATA_DIR = Path(os.environ.get("ICP_DATA_DIR", _paths.ICP_DATA))
OUTPUT_DIR = Path(os.environ.get("ICP_OUTPUT_DIR", _paths.ICP_OUT))
CACHE_DIR = DATA_DIR / "_pipeline_cache"

# ============================================================ Raw Source Files
ENGAGEMENT_FILE = "Engagement List 12092026.xlsx"
ENGAGEMENT_SHEET = "Engagement List 12092026"
ENGAGEMENT_COLS = [
    "CSID",
    "Employment Status",
    "Category",
    "Engagement ID",
    "Client Name",
    "Shortcode",
    "Engagement Status",
    "Engagement Date",
    "Disengagement Date",
    "Top Division",
    "Vertiocal (based on Mystaff)",
    "JP Category (All)",
    "JP Title (All)",
    "Designation (Current SC 12092026)",
    "Department (Current SC 12092026)",
]

MYSTAFF_FILE = "CONFIDENTIAL Mystaff 12142026.xlsx"
MYSTAFF_SHEET = "MyStaff"
MYSTAFF_DESIRED_COLS = [
    "Shortcode",
    "Client",
    "Active",
    "CRM Company ID",
    "Custom_Division (Hubspot)",
    "Office Address State",
    "Office Address Country",
    "Internal (Yes / No)",
    "Total Staff",
    "Industry Hubspot",
    "Industry Roll Up",
]

# MyStaff 12142026 (like 11092026) has misaligned Industry Hubspot / Industry Roll Up columns
# (verified: only 10% accounting / 15% real estate / 3% legal client-name alignment).
# While Custom_Division (Hubspot), Active, Internal, and Office Address come from 12142026,
# we pull verified aligned Industry columns from the Oct 5 MyStaff extract unless the primary
# file passes the automated alignment guard (>= INDUSTRY_ALIGNMENT_MIN_SHARE).
USE_INDUSTRY_FALLBACK = True
INDUSTRY_FALLBACK_FILE = Path(
    os.environ.get(
        "ICP_INDUSTRY_FALLBACK_FILE",
        _paths.CLIENT_PROPENSITY_DATA / "CONFIDENTIAL Mystaff 10052026.xlsx",
    )
)
INDUSTRY_FALLBACK_SHEET = "MyStaff"
INDUSTRY_ALIGNMENT_MIN_SHARE = 0.60

GROWTH_OPP_GLOB = "*-growth-opportunity-*.xlsx"

EXTRACT_SOURCE_DATES = {
    "engagement": "2026-12-09",
    "mystaff": "2026-12-14",
    "mystaff_industry_fallback": "2026-10-05",
    "growth_opportunity": "2026-11-24",
}

# Pin run date to engagement extract date for reproducible cohorts & right-censoring.
# Set to None to use max(Engagement Date).
AS_OF_DATE: str | None = "2026-12-09"


def as_of() -> pd.Timestamp:
    return pd.Timestamp(AS_OF_DATE or pd.Timestamp.today()).normalize()


# ============================================================ Cleaning Rules
INTERNAL_NAME_PATTERN = r"cloudstaff|staff pool|internal business|pd training|^test\b|\bqa\b"
NON_CLIENT_SHORTCODES = {"CSTREENGAGE", "CLOUDSTAFF"}
HUB_SHARE_EXCLUDE = 0.50

# ============================================================ Enrichment / Taxonomies
# Tiny or duplicate JP Categories merged (matching Client Propensity)
JP_CATEGORY_MAP = {
    "Design & Multimedia": "Creative, Design & Multimedia",
    "Technical Support Services": "IT Network Systems/Support",
    "Ecommerce IT": "Ecommerce",
    "Coworker": None,
}
JP_PREFIX_PATTERN = r"^JP-\d+\s+"

# Industry groups with fewer than this many clients roll up to their 6-sector parent in models
INDUSTRY_SECTOR_FALLBACK_N = 30

# Company size bands (matching Client Propensity / Apollo / LinkedIn cut-points)
SIZE_BAND_EDGES = [0, 10, 50, 200, float("inf")]
SIZE_BAND_LABELS = ["1-10", "11-50", "51-200", "201+"]

# Macro-region grouping for Global + APAC vs AMER/EMEA profile cuts
APAC_COUNTRIES = {"Australia", "New Zealand", "Singapore", "Hong Kong", "Philippines"}
AMER_EMEA_COUNTRIES = {"United States", "Canada", "United Kingdom", "Ireland", "United Arab Emirates"}

# ============================================================ Cohort & Milestone Definitions
COHORT_START_DATE = "2021-01-01"   # Strict 5-year window (2021+), matching Client Propensity
ENTRY_HOLD_DAYS = 60               # 2-month hold for 1-3 start AND 5-9 cohort entry
LAUNCH_CHECK_DAY = 30              # Check active 1-3 seats at day 30 AND day 60
MILESTONE_HOLD_DAYS = 30           # Confirmed seat milestone (filters replacement spikes)
CHURN_GRACE_DAYS = 30              # Zero-seat gap > 30d = churn; <= 30d = backfill
REPLACE_WINDOW_DAYS = 62           # Start within 62d of an exit = replacement (client_growth_5plus)

HORIZONS_MONTHS = (6, 12, 18, 24)
MONTH_DAYS = 30.4375               # 6m=183d, 12m=365d, 18m=548d, 24m=730d


def horizon_days(months: int) -> int:
    return int(round(months * MONTH_DAYS))


# Cohort C (5-9 -> 20+) snapshot settings (dual grain: client-level for profiles, 90d snapshots for ML)
SNAP_STEP_DAYS = 90

# ============================================================ Modeling & Statistical Thresholds
MIN_POSITIVES_FOR_MODEL = 15       # Hard gate: descriptive-only below 15 positives
MIN_GROUP_TEST = 20                # Groups < 20 flagged small and excluded from significance claims
MIN_GROUP_RANK = 30                # Groups >= 30 named / ranked (cs-dashboard rule)

PS_C = 0.5                         # Logistic regression regularization (matching Client Propensity)
PS_MIN_LEVEL_N = 15                # Category levels with < 15 training rows pooled
CV_FOLDS = 5
RANDOM_STATE = 7
BOOT_N = 300

TOP_START_DEPTS = 12
TOP_CUSTOM_DIVISIONS = 15
BAND_LABELS = ["Low", "Medium", "High"]

# ============================================================ Lookalike (Weighted Gower) Settings
LOOKALIKE_TOP_K = 5                # Mean similarity to top-K historical winners (handles multi-modal ICPs)
LOOKALIKE_MIN_SHARED_CORE = 3      # Require at least 3 shared non-Unknown Core traits
LOOKALIKE_WEIGHTS_1_3 = {
    "industry_group": ("cat", 2.5),
    "industry_sector": ("cat", 1.0),
    "custom_division": ("cat", 2.0),
    "country": ("cat", 1.5),
    "start_jp_category": ("cat", 2.0),
    "seats_band_num": ("num", 1.5),       # starting seats (1/2/3) vs current seats (1/2/3)
    "n_depts_cur": ("num", 1.0),
    "emp_band_ord": ("ord", 1.5),         # Enriched Size Layer (skipped cleanly if Unknown on either side)
    "revenue_band_ord": ("ord", 1.0),
}
LOOKALIKE_WEIGHTS_5_9 = {
    "industry_group": ("cat", 2.5),
    "industry_sector": ("cat", 1.0),
    "custom_division": ("cat", 2.0),
    "country": ("cat", 1.5),
    "start_jp_category": ("cat", 1.5),
    "seats_band_num": ("num", 1.5),       # seats at anchor / now (5..9)
    "n_depts_cur": ("num", 1.5),
    "hires_180d": ("num", 1.0),
    "emp_band_ord": ("ord", 1.5),         # Enriched Size Layer
    "revenue_band_ord": ("ord", 1.0),
}

MODEL_VERSION = "icp-v1.0 (2021+ 5y; 60d hold; 30d milestone; Custom_Division + two-layer size; hybrid Gower lookalikes)"
