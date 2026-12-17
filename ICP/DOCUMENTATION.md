# ICP (Ideal Customer Profile) Analytics — Business Rules & Code Guide

**Model version:** `icp-v1.0` · **Code:** `ICP/` · **Data & Named Outputs:** `OneDrive/Desktop/Projects/ICP/` (outside git)

---

## 1. Business Questions Answered

1. **1–3 → 5+ seats:** Which clients starting with 1–3 seats (held 60 days) reach and hold 5+ seats (≥ 30 days) within 6, 12, 18, and 24 months?
2. **1–3 → 20+ seats:** Which clients starting with 1–3 seats (held 60 days) reach and hold 20+ seats within 6, 12, 18, and 24 months? *(Rare event: < 15 positives → descriptive case-study roster + Gower lookalike matching only.)*
3. **5–9 → 20+ seats:** Which clients holding 5–9 seats (≥ 60 consecutive days, never ≥ 20 before) reach and hold 20+ seats within 6, 12, 18, and 24 months?
4. **ICP Characteristics:** Defining firmographics, `Custom_Division (Hubspot)`, role (`JP Category` / `JP Title Base`), starting shape, early engagement behavior, and company size / revenue across Global, APAC, and AMER/EMEA cuts.
5. **Current Lookalikes:** Ranked lists of current active 1–3 seat and 5–9 seat clients using hybrid CV propensity + weighted Gower lookalike similarity (0–100 score, matching traits, top 3 historical twins), plus a reusable ICP Profile Scorecard for future prospect scoring.

---

## 2. Core Business Rules (`config.py`)

| Rule | Setting | Detail |
|---|---|---|
| **Historical window** | `COHORT_START_DATE = "2021-01-01"` | Strict 5-year window aligned with `Client Propensity`. |
| **Engagement cleaning** | `step1_load.clean_engagement` | Combines `client_growth_5plus.ipynb` Step 2 + `Client Propensity`: drops duplicate `Engagement ID`, blank shortcodes, `CS*` / internal / test / QA accounts, MyStaff `Internal = Yes`, accounts with ≥ 50% `Hub` share, `bench` rows, invalid/missing dates, zero-day no-show placements (`start == end`), and future starts. |
| **Entry hold (2 months)** | `ENTRY_HOLD_DAYS = 60` | **1–3 start:** active 1–3 seats continuously across days 30–60 (`min_seats_30_60d >= 1`, `max_seats_0_60d <= 3`). **5–9 entry:** consecutive ≥ 60-day spell entirely inside `[5, 9]` seats, never ≥ 20 before. Anchor `t0` = end of the 60d hold. |
| **Milestone hold** | `MILESTONE_HOLD_DAYS = 30` | Client must hold ≥ 5 (or ≥ 20) seats for at least 30 consecutive days so brief replacement overlaps do not trigger false positives. |
| **Right-censoring** | `obs_days_after_t0 >= h_days + 30` | Only clients observed for the full horizon `h ∈ {6, 12, 18, 24}` months plus the 30-day hold enter that horizon's denominator. |
| **Dual grain (5–9 → 20+)** | `SNAP_STEP_DAYS = 90` | Client-level (first 60d hold) for headline rates, rosters, and ICP profiles; 90-day snapshots with client-grouped 5-fold CV for the propensity model. |
| **Minimum positives gate** | `MIN_POSITIVES_FOR_MODEL = 15` | Any cohort/horizon with `< 15` positives is reported descriptively only (no ML model fitted). |
| **MyStaff industry alignment guard** | `INDUSTRY_ALIGNMENT_MIN_SHARE = 0.60` | `CONFIDENTIAL Mystaff 12142026.xlsx` has misaligned `Industry Hubspot` / `Industry Roll Up` (10% Accounting / 15% Real Estate / 3% Legal name match), whereas `Custom_Division (Hubspot)` and Office/Active fields are aligned. `step1_load.py` automatically detects this and pulls verified aligned Industry columns from `CONFIDENTIAL Mystaff 10052026.xlsx` until a cleanly re-exported MyStaff file replaces it. |
| **Two-layer ICP profile** | Core vs Size Layer | Core Layer (100% coverage) powers unbiased historical rates and models. Enriched Size Layer (`Employees` ex-Cloudstaff seats, `Revenue USD`, `Strategic tier` parsed from AMER/APAC Growth Opportunity files) is profiled **strictly within researched clients** to avoid survivorship bias, and contributes cleanly as a missing-safe dimension in Gower lookalike matching. |
| **JP Title / Category cleanup** | `cloudstaff_dev.common.jp_titles.backfill_jp` | Strips `JP-NN ` prefixes and seniority noise, applies `JP_CATEGORY_MAP` merges, and runs the strict backfill cascade. |
| **Brand exclusion** | — | Brand (Cloudstaff vs OptiBPO) is excluded from models and profiles, matching `Client Propensity`. |
| **Confidentiality** | `OUTPUT_DIR = Projects/ICP/Outputs` | Named client rosters, lookalike shortlists, and historical twins are written strictly outside git. `ICP_Analytics.ipynb` displays aggregate tables and charts only. |

---

## 3. Running the Pipeline

```powershell
# Run end-to-end (writes Excel workbook + cs-dashboard JSON to OneDrive ICP/Outputs)
& '.venv\Scripts\python.exe' ICP/run_pipeline.py

# Run unit & invariant tests
& '.venv\Scripts\python.exe' -m pytest tests/test_icp_pipeline.py -v
```

### Future Dashboard Handoff (`cs-dashboard`)
`step6_outputs.py` writes `<as_of>_icp_dashboard_data.json` following `.claude/skills/cs-dashboard/SKILL.md` (`{meta, qa, rows, ...}`, zero `NaN` values) so a Cloudstaff HTML dashboard can be built directly on top without changing the analytical pipeline.
