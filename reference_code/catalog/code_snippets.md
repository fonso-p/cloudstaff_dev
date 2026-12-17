# Reusable Code Snippets & Canonical Usage Patterns

> **Purpose:** Fast, copy-pasteable Python & CLI recipes for `cloudstaff_dev`.
> - **Already in `src/cloudstaff_dev/`:** Canonical imports and CLI commands only (single source of truth; internal code is not duplicated here).
> - **Not yet in `src/cloudstaff_dev/`:** Concise, verified patterns extracted from active project scripts and notebooks, with exact repo-relative source links (`../../...`).
> - **Python interpreter:** On Windows, always run from the repo root via `.venv\Scripts\python.exe` (installed editable via `uv sync`; `python` is not assumed on `PATH`).

## Quick Navigation

1. [Paths & Environment Setup](#1-paths--environment-setup)
2. [Company Keys, Industry, JP Titles & Roles](#2-company-keys-industry-jp-titles--roles)
3. [Loading Common Internal Exports](#3-loading-common-internal-exports)
4. [Running Signals, Registers & Lead Grading Pipelines](#4-running-signals-registers--lead-grading-pipelines)
5. [Priority & Lead Scoring](#5-priority--lead-scoring)
6. [Modeling, Survival & Statistical Helpers](#6-modeling-survival--statistical-helpers)
7. [NLP, Embeddings & LLM Helpers](#7-nlp-embeddings--llm-helpers)
8. [Dashboards, Excel Automation & Verification](#8-dashboards-excel-automation--verification)

---

## 1. Paths & Environment Setup

All external data stays outside git under two roots managed by [`paths.py`](../../src/cloudstaff_dev/common/paths.py):
- `PROJECTS` (default OneDrive `Desktop/Projects`, override `CS_PROJECTS_DIR`): synced inputs, outputs, and dashboards.
- `LOCAL` (default `~/cloudstaff_data`, override `CS_LOCAL_DIR`): unsynced SQLite DBs, bulk register caches, and model caches.

### 1.1 Resolving Shared Folders, Newest Files & Lead List Paths

**Source:** [`src/cloudstaff_dev/common/paths.py`](../../src/cloudstaff_dev/common/paths.py#L27-L121)

```python
from cloudstaff_dev.common import paths

# Roots & shared locations
repo_root = paths.REPO
projects_dir = paths.PROJECTS              # override via CS_PROJECTS_DIR
local_dir = paths.LOCAL                    # override via CS_LOCAL_DIR
shared_data = paths.SHARED_DATA            # PROJECTS / "Data"
competitor_csv = paths.COMPETITOR_MAP      # Competitor CV extraction map

# Newest file by filename (date-stamped names); exclude substrings if needed
latest_propensity = paths.newest(
    paths.PROPENSITY_INPUTS,
    "*_Propensity_Extract_propensity_accounts.csv",
)
latest_priority = paths.newest(
    paths.ACCOUNT_PRIORITY_OUT,
    "priority_company_info_combined*.xlsx",
    exclude=("MOCK",),
)

# Newest Staff Central "Staff Report with Details*.xlsx" under SHARED_DATA
# Note: sorts by file mtime (dd-Mon-yyyy names do not sort lexicographically)
staff_xlsx = paths.staff_report()

# All 4 folders for a lead list (inputs, work, collected, grades)
emea = paths.lead_list("apollo_emea")
paths.ensure(emea["work"], emea["collected"], emea["grades"])
```

### 1.2 Standard CLI Arguments for Lead-List Scripts

**Source:** [`src/cloudstaff_dev/common/paths.py`](../../src/cloudstaff_dev/common/paths.py#L85-L102)

```python
import argparse
from cloudstaff_dev.common import paths

ap = argparse.ArgumentParser()
paths.add_list_args(ap, out=True)          # adds --list, --companies, --db, --out
args = paths.resolve_list_args(ap.parse_args())
# Populates args.work, args.companies, args.db, args.out from paths.lead_list(args.list)
```

### 1.3 Loading API Secrets (Env Vars First, `.env` Fallback)

**Source:** [`src/cloudstaff_dev/common/env.py`](../../src/cloudstaff_dev/common/env.py#L9-L29) · Template: [`.env.example`](../../.env.example)

```python
from cloudstaff_dev.common import env

# Reads os.environ first, falling back to repo-root .env (git-ignored)
ch_api_key = env.get("COMPANIES_HOUSE_API_KEY")
adzuna_id = env.get("ADZUNA_APP_ID")       # trial-only script; never feed grading
adzuna_key = env.get("ADZUNA_APP_KEY")

all_dotenv = env.read_env()                # dict of KEY -> VALUE (missing file -> {})
```

---

## 2. Company Keys, Industry, JP Titles & Roles

> **Replacing Legacy `reference_code/` & `references/` Shims:**
> Do **not** add `reference_code/` or `references/mystaff_industry/` to `sys.path`. Those files ([`reference_code/company_keys.py`](../../reference_code/company_keys.py), [`reference_code/JP_titles_cat_cleaning/jp_titles.py`](../../reference_code/JP_titles_cat_cleaning/jp_titles.py), and [`references/mystaff_industry/mystaff_industry.py`](../../references/mystaff_industry/mystaff_industry.py)) are thin backward-compatibility shims kept only for older notebooks. Always import directly from `cloudstaff_dev.common.*`.

### 2.1 Company Name, Domain, Register Number & Rename Normalisation

**Source:** [`src/cloudstaff_dev/common/company_keys.py`](../../src/cloudstaff_dev/common/company_keys.py#L30-L179)

```python
from cloudstaff_dev.common.company_keys import (
    ch_number,
    clean_name,
    core_name,
    name_key,
    name_pattern,
    not_english,
    root_domain,
    split_renamed,
)

# 1. Strip Apollo taglines / suffixes / ALL-CAPS noise first
clean = clean_name("ACME CARE GROUP | Compassionate Support")    # "Acme Care Group"

# 2. Joining key (lowercased, '&' -> 'and', drops legal/generic words)
# Warning: never join standalone on 1-word keys without domain/location corroboration
key = name_key("Acme Care Group Pty Ltd")                        # "acme care"

# 3. Search/display name (keeps casing, strips legal suffix only)
display = core_name("Acme Care Pty Ltd")                         # "Acme Care"

# 4. Root domain (always preferred over name_key when both sides have a domain)
dom = root_domain("https://www.acmecare.co.uk/about")            # "acmecare.co.uk"

# 5. Canonical 8-character UK Companies House number
reg_num = ch_number("SC12345")                                   # "SC012345"
reg_num2 = ch_number("123456")                                   # "00123456"

# 6. Whole-word regex and non-English filter
pat = name_pattern("Acme Care")
is_foreign = not_english(article_text)                           # True if >=60 words & <8% English stopwords

# 7. Evidence-backed Apollo rename parsing ("OldCo Now NewCo" / "now part of" / "formerly")
rn = split_renamed(
    "OldCo Care Now NewCo Care",
    evidence=["https://newcocare.co.uk"],
    others=[("NewCo Care", "https://newcocare.co.uk")],
)
# -> {"name": "NewCo Care", "former_name": "OldCo Care", "parent": "", "same_as": "NewCo Care", "check": False, ...}
```

### 2.2 Canonical 18-Group / 6-Sector Industry Taxonomy

**Source:** [`src/cloudstaff_dev/common/industry.py`](../../src/cloudstaff_dev/common/industry.py#L43-L116) · Mapping CSV: [`references/mystaff_industry/industry_mapping.csv`](../../references/mystaff_industry/industry_mapping.csv)

```python
from cloudstaff_dev.common.industry import (
    GROUPS,
    INDUSTRY_GROUPS,
    INDUSTRY_MAP,
    INDUSTRY_SECTOR,
    ROLLUP_MAP,
    SECTORS,
    classify,
    classify_frame,
    unrecognised,
)

# Single-record classification (HubSpot label first, Industry Roll Up fallback)
group, sector, source = classify("Computer Software")
# -> ("Technology", "Technology & Media", "Industry Hubspot")

group2, sector2, source2 = classify("-", rollup="Accounting Services")
# -> ("Accounting", "Financial & Professional Services", "Industry Roll Up")

# DataFrame classification (adds industry_group, industry_sector, industry_source)
df = classify_frame(df, hubspot_col="Industry Hubspot", rollup_col="Industry Roll Up")

# HubSpot-only reports (no Roll Up column)
hs_df = classify_frame(hs_df, hubspot_col="Industry", rollup_col=None)

# Detect newly introduced raw labels missing from industry_mapping.csv
new_labels = unrecognised(df["Industry Hubspot"])
```

### 2.3 Staff Central JP Title Cleaning & Strict Backfill

**Source:** [`src/cloudstaff_dev/common/jp_titles.py`](../../src/cloudstaff_dev/common/jp_titles.py#L122-L314)

```python
from cloudstaff_dev.common.jp_titles import (
    TYPO_FIXES,
    backfill_jp,
    fix_typos,
    strip_seniority,
    strip_title,
)

# Strip typos + seniority/levels/roman numerals ("Senior Tax Accountant Level 2" -> "Tax Accountant")
df["title_base"] = strip_title(df["JP Title (All)"])

# Strict non-guessing backfill cascade (blocks ambiguous or low-support keys instead of guessing)
filled, reports = backfill_jp(
    df,
    des_col="Designation (All)",
    title_col="JP Title (All)",
    cat_col="JP Category (All)",
    min_support=2,
    manual_title={"sr accountant": "Accountant"},      # lowercase designation -> title base
    manual_cat={"accountant": "Accounting"},           # lowercase title base -> category
    keep_source_cols=True,
)
# Added columns: "JP Title Base", "JP Title Base (Filled)", "JP Category (Filled)",
#                "title_source", "category_source"
# Review audit outputs:
# reports["title_source_counts"], reports["category_source_counts"],
# reports["title_conflicts"], reports["category_conflicts"], reports["unfilled_rows"]
```

### 2.4 Matching Posted Job Titles to Cloudstaff Roles (`RoleMatcher`)

**Source:** [`src/cloudstaff_dev/common/roles.py`](../../src/cloudstaff_dev/common/roles.py#L24-L72)

```python
from cloudstaff_dev.common import paths
from cloudstaff_dev.common.roles import RoleMatcher, catalogue, clean_title

# Uses MiniLM cosine similarity against Staff Central JP titles (we fill >= 0.80, possible >= 0.62, on-site regex first)
matcher = RoleMatcher(paths.staff_report())
matches = matcher.match([
    "Senior Management Accountant - London",
    "Night Care Assistant (Full Time)",
])
# Returns DataFrame: title, clean, base, verdict ("on-site"|"we fill"|"possible"|"no match"),
#                    jp_title, jp_category, similarity
```

---

## 3. Loading Common Internal Exports

Recurring data-loading patterns not yet centralized in `src/cloudstaff_dev/common/`.

### 3.1 Cached Excel Loader & Common Type Cleaners (`clean_id`, `clean_date`)

**Sources:** [`ICP/icp_pipeline/step1_load.py`](../../ICP/icp_pipeline/step1_load.py#L24-L89) · [`Client Propensity/mi_pipeline/step1_format.py`](../../Client%20Propensity/mi_pipeline/step1_format.py#L11-L45) · [`Disengagement/SC_disengagement.ipynb`](../../Disengagement/SC_disengagement.ipynb) (Cell 3, L25–39)

```python
import pickle
from pathlib import Path
import pandas as pd

def clean_id(s: pd.Series) -> pd.Series:
    """Trimmed string ID; blanks -> NA; strips Excel float '.0' suffix ('12345.0' -> '12345')."""
    out = s.astype("string").str.strip().replace({"": pd.NA, "-": pd.NA, "nan": pd.NA, "None": pd.NA})
    return out.str.replace(r"\.0+$", "", regex=True)

def clean_date(s: pd.Series, fill=None) -> pd.Series:
    """Calendar-date datetime64[ns] (time stripped) for safe join keys."""
    d = pd.to_datetime(s, errors="coerce").dt.normalize()
    return (d.fillna(fill) if fill is not None else d).astype("datetime64[ns]")

def load_excel_cached(cache_key: str, path: Path, sheet: str | int = 0,
                      desired_cols: list[str] | None = None, cache_dir: Path | None = None) -> pd.DataFrame:
    """Load an Excel sheet as strings with (path, mtime, size, sheet, cols) pickle cache outside git."""
    st = path.stat()
    stamp = (str(path.resolve()), st.st_mtime, st.st_size, sheet, tuple(desired_cols or ()))
    cache_path = (cache_dir / f"{cache_key}.pkl") if cache_dir else None
    if cache_path and cache_path.exists():
        saved = pickle.loads(cache_path.read_bytes())
        if saved.get("stamp") == stamp:
            return saved["df"]
    if desired_cols is not None:
        want = set(desired_cols)
        # Callable usecols prevents failure when Excel has duplicate headers (e.g. 'CRM Company ID.1')
        df = pd.read_excel(path, sheet_name=sheet,
                           usecols=lambda c: str(c) in want or str(c).split(".")[0] in want, dtype=str)
    else:
        df = pd.read_excel(path, sheet_name=sheet, dtype=str)
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(pickle.dumps({"stamp": stamp, "df": df}))
    return df
```

### 3.2 Loading MyStaff (With Trailing-Blank Strip & Industry Alignment-Bug Guard)

MyStaff Excel exports contain ~1,048,000 formatted blank trailing rows, occasional duplicate `CRM Company ID` headers, and — in exports `11092026` and `12142026` — row-shifted `Industry Hubspot` / `Industry Roll Up` columns (4–15% name match vs 82–100% on `10052026`). Always strip blank `Shortcode` rows and verify alignment before modeling.

**Sources:** [`ICP/icp_pipeline/step1_load.py`](../../ICP/icp_pipeline/step1_load.py#L92-L145) · [`Marketing Intelligence/account_priority/format_priority_data.ipynb`](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb) (Cell 17)

```python
import pandas as pd
from cloudstaff_dev.common.industry import classify_frame

ALIGNMENT_RULES = [
    ("Accounting", r"account|tax|cpa|bookkeep", r"account"),
    ("Real Estate", r"realty|real estate|property", r"real estate|property"),
    ("Legal", r"\blaw\b|legal|attorney|solicitor", r"legal|law"),
]

def check_industry_alignment(df: pd.DataFrame, name_col="Client",
                             industry_col="Industry Hubspot", min_share: float = 0.60) -> dict:
    """Detect row-shifted MyStaff Industry columns via client-name sanity checks."""
    nm = df[name_col].fillna("").astype(str).str.lower()
    ind = df[industry_col].fillna("").astype(str).str.lower()
    checks, shares = {}, []
    for label, name_pat, ind_pat in ALIGNMENT_RULES:
        sub = df[nm.str.contains(name_pat, regex=True)]
        if len(sub):
            sh = float(ind.loc[sub.index].str.contains(ind_pat, regex=True).mean())
            checks[label] = {"n": int(len(sub)), "match_share": round(sh, 3)}
            shares.append(sh)
    mean_share = sum(shares) / len(shares) if shares else 0.0
    return {"passed": bool(shares and mean_share >= min_share), "mean_share": round(mean_share, 3), "checks": checks}

# Usage: drop ~1M empty rows, coalesce duplicate CRM IDs, verify alignment, classify
mystaff = raw_mystaff[clean_id(raw_mystaff["Shortcode"]).notna()].copy()
audit = check_industry_alignment(mystaff)
if not audit["passed"]:
    raise ValueError(f"MyStaff Industry columns appear row-shifted (mean_share={audit['mean_share']}); use verified fallback.")
mystaff = classify_frame(mystaff, hubspot_col="Industry Hubspot", rollup_col="Industry Roll Up")
```

### 3.3 Loading Staff Central (`Staff Report with Details` & `SC Engagement List`)

`Staff Report with Details` is a current snapshot (one row per staffer, with occasional duplicate `CSID`s). Deduplicate preferring currently engaged rows then latest engagement date. Always strip `.0` from `CSID`/`Engagement ID` before joining to `SC Engagement List`.

**Sources:** [`Client Propensity/mi_pipeline/step1_format.py`](../../Client%20Propensity/mi_pipeline/step1_format.py#L49-L83) · [`ICP/icp_pipeline/step1_load.py`](../../ICP/icp_pipeline/step1_load.py#L241-L306)

```python
import pandas as pd
from cloudstaff_dev.common import paths

def load_staff_report_dedup(path=None) -> pd.DataFrame:
    """Read newest Staff Report with Details and deduplicate to 1 row per CSID."""
    path = path or paths.staff_report()
    cols = ["CSID", "Engagement ID", "Department (All)", "JP Category (All)",
            "JP Title (All)", "Designation (All)", "Engagement Status (All)", "Engagement Date"]
    df = pd.read_excel(path, usecols=cols, dtype=str)
    df["CSID"] = clean_id(df["CSID"])
    df["Engagement ID"] = clean_id(df["Engagement ID"])
    df["_eng_date"] = clean_date(df["Engagement Date"])
    df["_engaged"] = df["Engagement Status (All)"].fillna("").str.strip().str.lower().eq("engage")
    return (
        df[df["CSID"].notna()]
        .sort_values(["CSID", "_engaged", "_eng_date"], ascending=[True, False, False], na_position="last")
        .drop_duplicates("CSID")
        .drop(columns=["_eng_date", "_engaged"])
    )
```

### 3.4 Loading HubSpot, Apollo & Propensity CSV Exports Safely

Two recurring pandas traps across HubSpot, Apollo, and Propensity/Scraper CSVs:
1. **String IDs turning into floats** (e.g. `crm_company_id` becoming `"12345.0"` when blanks exist): always pass `dtype=str` on ID columns.
2. **Literal `"None"` turning into `NaN`**: in scoring and scraper CSVs, `"None"` means *"checked, nothing found"* (0.0), distinct from blank `""` (*"never checked"*). Always pass `keep_default_na=False, na_values=[""]`.

**Sources:** [`src/cloudstaff_dev/leads/apollo.py`](../../src/cloudstaff_dev/leads/apollo.py#L18-L67) · [`Marketing Intelligence/account_priority/format_priority_data.ipynb`](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb) (Cells 17, 63) · [`Client Propensity/mi_pipeline/step5_extract.py`](../../Client%20Propensity/mi_pipeline/step5_extract.py)

```python
import pandas as pd
from cloudstaff_dev.common import paths
from cloudstaff_dev.leads.apollo import extract_apollo, standardise
from cloudstaff_dev.leads.config import use

# 1. Apollo contact exports -> 1 lead per account + seniority-ranked contacts (canonical package call)
use("apollo_emea")
raw_apollo, source_files = extract_apollo(paths.lead_list("apollo_emea")["inputs"])
leads_df, contacts_df = standardise(raw_apollo)

# 2. HubSpot company report export (newest file in HUBSPOT_INPUTS)
hs_path = paths.newest(paths.HUBSPOT_INPUTS, "hubspot-core-report-*.xlsx")
hs_df = pd.read_excel(hs_path, sheet_name=0, dtype={"Record ID": str})

# 3. Propensity extract CSV (preserve string IDs)
acc_csv = paths.newest(paths.PROPENSITY_INPUTS, "*_Propensity_Extract_propensity_accounts.csv")
prop_df = pd.read_csv(acc_csv, dtype={"shortcode": str, "crm_company_id": str})

# 4. Scraper / Priority Score CSVs (preserve literal "None" as valid string, not NaN)
scored_csv = pd.read_csv("company_summary.csv", keep_default_na=False, na_values=[""])
```

### 3.5 Event-Driven Daily Headcount Timeline & Held Milestones

Shared across Client Propensity, ICP, Disengagement, and Churn Analysis: computes exact daily headcount and continuous `>= target_seats` runs held for `>= hold_days` (default 30 days, filtering replacement-overlap spikes) without materialising a client×day grid.

**Sources:** [`Client Propensity/mi_pipeline/step3_features.py`](../../Client%20Propensity/mi_pipeline/step3_features.py#L36-L60) · [`ICP/icp_pipeline/step3_cohorts.py`](../../ICP/icp_pipeline/step3_cohorts.py#L23-L73) · [`Disengagement/SC_disengagement.ipynb`](../../Disengagement/SC_disengagement.ipynb) (Cell 4, L344–355)

```python
import pandas as pd

def build_timeline_and_held_runs(eng: pd.DataFrame, as_of: pd.Timestamp,
                                 target_seats: int = 5, hold_days: int = 30):
    """eng requires columns: shortcode, start (datetime64), end (datetime64 or NaT)."""
    eng = eng[eng["start"] <= as_of].copy()
    is_active = eng["end"].isna() | (eng["end"] >= as_of)
    starts = eng[["shortcode", "start"]].rename(columns={"start": "date"}).assign(delta=1)
    ends = eng.loc[~is_active, ["shortcode", "end"]].rename(columns={"end": "date"}).assign(delta=-1)
    tl = (
        pd.concat([starts, ends], ignore_index=True)
        .groupby(["shortcode", "date"], as_index=False)["delta"].sum()
        .sort_values(["shortcode", "date"])
        .reset_index(drop=True)
    )
    tl["active_staff"] = tl.groupby("shortcode")["delta"].cumsum()

    sc = tl["shortcode"]
    above = tl["active_staff"] >= target_seats
    prev_above = above.groupby(sc).shift(fill_value=False).astype(bool)
    run_start = above & ~prev_above
    run_end = tl["date"].where(~above & prev_above).groupby(sc).bfill()
    runs = pd.DataFrame({
        "shortcode": sc[run_start],
        "run_start": tl.loc[run_start, "date"],
        "run_end": run_end[run_start].fillna(as_of),
    })
    held = runs[(runs["run_end"] - runs["run_start"]).dt.days >= hold_days]
    return tl, held.groupby("shortcode")["run_start"].min()
```

### 3.6 Ex-Cloudstaff Company Size Adjustment (Audit-Hardened)

Prefer this ICP pattern over `.clip(lower=1)` so companies where `peak_seats >= employees_parsed` become `Unknown` (`NaN`) rather than falling into `1-10`.

**Source:** [`ICP/icp_pipeline/step3_cohorts.py`](../../ICP/icp_pipeline/step3_cohorts.py#L293-L306)

```python
import numpy as np
import pandas as pd

def adjust_company_employees(df: pd.DataFrame,
                             edges=(0, 10, 50, 200, float("inf")),
                             labels=("1-10", "11-50", "51-200", "201+")):
    raw_emp = df["employees_raw"].fillna("").astype(str)
    onshore_only = raw_emp.str.contains(r"\bonshore\b", case=False)
    excl_cs = raw_emp.str.contains(r"\bexclud\w*\b.{0,25}\b(?:cloudstaff|offshore)\b", case=False)
    incl_ours = raw_emp.str.contains(r"\b(?:cloudstaff|offshore)\b", case=False) & ~onshore_only & ~excl_cs
    own_emp = df["employees_parsed"] - df["peak_seats"].fillna(0)
    own_emp = own_emp.where(own_emp > 0, np.nan)
    emp_adj = df["employees_parsed"].where(onshore_only | excl_cs, own_emp).where(~incl_ours)
    band = pd.cut(emp_adj, bins=edges, labels=labels).astype("string").fillna("Unknown")
    return emp_adj, band
```

---

## 4. Running Signals, Registers & Lead Grading Pipelines

### 4.1 Lead List Orchestrator CLI (`cloudstaff_dev.leads`)

**Sources:** [`src/cloudstaff_dev/leads/__main__.py`](../../src/cloudstaff_dev/leads/__main__.py) · [`src/cloudstaff_dev/leads/pipeline.py`](../../src/cloudstaff_dev/leads/pipeline.py)

```powershell
# Inspect configured lead lists (Marketing Intelligence/lead_lists/*/list.toml)
.venv\Scripts\python.exe -m cloudstaff_dev.leads lists

# Dry-run to inspect every subprocess command before running
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --dry-run

# Full collect -> grade -> build + headless check (add --download monthly for fresh CQC/PSC zips)
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --download

# Resume from a step, run selected steps only, or skip steps
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --from grade
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --only cqc,contracts,grade,build
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --skip news,parents

# Standalone grade, dashboard build, monthly UK Industry Trends, and People-in-News review workbook
.venv\Scripts\python.exe -m cloudstaff_dev.leads grade apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads build apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads trends --download
.venv\Scripts\python.exe -m cloudstaff_dev.leads.people_news apollo_emea
```

### 4.2 Signals, Registers & Segment Mode CLI (`cloudstaff_dev.signals`)

**Sources:** [`src/cloudstaff_dev/signals/__main__.py`](../../src/cloudstaff_dev/signals/__main__.py) · [`src/cloudstaff_dev/signals/registers/`](../../src/cloudstaff_dev/signals/registers/)

```powershell
# Company mode: filings -> news (+ full-text read) -> careers jobs -> NLP -> export
.venv\Scripts\python.exe -m cloudstaff_dev.signals filings --companies companies.csv --registers au,uk
.venv\Scripts\python.exe -m cloudstaff_dev.signals run --companies companies.csv --lookback-days 180 --read-articles
.venv\Scripts\python.exe -m cloudstaff_dev.signals jobs --companies companies.csv
.venv\Scripts\python.exe -m cloudstaff_dev.signals nlp run --scope company --stages entities,events
.venv\Scripts\python.exe -m cloudstaff_dev.signals export --lookback-days 180

# UK register collectors (support --list apollo_emea via paths.add_list_args)
.venv\Scripts\python.exe -m cloudstaff_dev.signals.registers.cqc --list apollo_emea --download
.venv\Scripts\python.exe -m cloudstaff_dev.signals.registers.contracts --list apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.signals.registers.ownership --list apollo_emea --download
.venv\Scripts\python.exe -m cloudstaff_dev.signals.registers.officers --list apollo_emea --dry-run

# Segment mode (industry tailwinds -> MI_OUTPUTS/segments/industry_trend.csv)
.venv\Scripts\python.exe -m cloudstaff_dev.signals segment list
.venv\Scripts\python.exe -m cloudstaff_dev.signals segment run --groups all --countries AU,UK
.venv\Scripts\python.exe -m cloudstaff_dev.signals segment read --target uncertain --max-per-segment 0
.venv\Scripts\python.exe -m cloudstaff_dev.signals segment export

# Standalone article reader CLI
.venv\Scripts\python.exe -m cloudstaff_dev.signals.reader "https://example.com/news/story" --chars 600
```

### 4.3 Python Entry Points: `Store`, `read_companies`, `read_article` & `LeadList`

**Sources:** [`src/cloudstaff_dev/signals/store.py`](../../src/cloudstaff_dev/signals/store.py#L48-L212) · [`src/cloudstaff_dev/signals/news/pipeline.py`](../../src/cloudstaff_dev/signals/news/pipeline.py#L35-L89) · [`src/cloudstaff_dev/signals/reader/__init__.py`](../../src/cloudstaff_dev/signals/reader/__init__.py) · [`src/cloudstaff_dev/leads/config.py`](../../src/cloudstaff_dev/leads/config.py#L18-L88)

```python
from cloudstaff_dev.common import paths
from cloudstaff_dev.leads.config import LeadList, available, use
from cloudstaff_dev.signals.news.pipeline import export, read_companies, run
from cloudstaff_dev.signals.reader import read_article
from cloudstaff_dev.signals.store import Store, dedupe_key, real_url

# 1. Inspect a lead list's configuration and paths
print(available())                                   # ["apollo_emea", ...]
lst = LeadList("apollo_emea")
use("apollo_emea")                                   # sets active global proxy `L`

# 2. Query the WAL-mode SQLite store directly (thread-safe)
store = Store(str(lst.jobs_db))
span = store.covered_span("apollo-123", "google")    # (earliest_date, latest_date) or None
card = store.profile("apollo-123")                   # cached 30-day website identity dict
unread = store.unread("apollo-123", min_match=0.6, limit=10)

# 3. Programmatic scrape + export
companies = read_companies(str(lst.companies))[:5]
run(companies, str(lst.jobs_db), sources=["google", "bing", "newsroom"],
    lookback_days=180, mode="auto", workers=6, read=None)
summary = export(str(lst.jobs_db), str(lst.collected), settings_path=None,
                 min_match=0.6, lookback_days=365)

# 4. Standalone non-raising article extraction (decodes Google News redirects, respects robots.txt)
res = read_article("https://example.com/news/story")
# res.status ("ok"|"blocked_robots"|...), res.text, res.final_url, res.published, res.location
```

---

## 5. Priority & Lead Scoring

### 5.1 Scoring Accounts with Live `dashboard_v3` Settings

**Source:** [`src/cloudstaff_dev/scoring/priority.py`](../../src/cloudstaff_dev/scoring/priority.py#L101-L348)

```python
import pandas as pd
from cloudstaff_dev.scoring.priority import (
    SCORING,                  # live SCORING_DASHBOARD_V3 (30 web / 30 news / 10 dia / 10 bpo / 20 fit NL; 30/30/15/25 OG)
    SCORING_PROFILES,         # workbook, dashboard_reference, dashboard, dashboard_v2, dashboard_v3
    act_now_bonus,
    known_mean_fill,
    percentile_tier,
    score_account,
    score_accounts,
    tiers,
    xl_round,
)

# Batch score a DataFrame of accounts (auto-computes known_mean_fill and per-goal percentile tiers)
as_of = pd.Timestamp.today().normalize()
scored = score_accounts(accounts_df, as_of=as_of, S=SCORING)
# Key output columns: priority_score, score_before_bonus, act_now_bonus, hot_trigger,
#                     act_now_triggers, tier ("Tier 1"|"Tier 2"|"Tier 3"), estimated_fields, data_coverage

# Excel half-away-from-zero rounding (avoids Python banker's rounding drift vs Excel)
pts = xl_round(12.35, 1)      # 12.4
```

### 5.2 Lead Grading Profile Overrides (`leads/rules.py`)

Pre-HubSpot leads have no website activity or Diamond referrals, so [`leads/rules.py`](../../src/cloudstaff_dev/leads/rules.py#L20-L72) redistributes `SCORING_DASHBOARD_V3` New Logo weights proportionally (`news: 50`, `fit: 33`, `bpo: 17`) and adds `Contract / partnership win` (`0.5`) and `Product launch` (`0.3`).

**Source:** [`src/cloudstaff_dev/leads/rules.py`](../../src/cloudstaff_dev/leads/rules.py#L20-L66)

```python
from cloudstaff_dev.leads.rules import (
    COMPOUND_EVENTS,
    CONFIDENCE_FACTOR,        # {"high": 1.0, "reviewed": 1.0, "medium": 0.5, "low": 0.5}
    NEW_EVENT_STRENGTH,       # {"Contract / partnership win": 0.5, "Product launch": 0.3}
    REGISTER_SCORED,          # {"M&A", "Expansion / new office", "Contract / partnership win"}
    SCORING as LEAD_SCORING,
)
from cloudstaff_dev.scoring.priority import score_accounts

# Score pre-HubSpot leads with the exact same scoring engine and lead-specific weights
lead_scores = score_accounts(leads_df, as_of=as_of, S=LEAD_SCORING)
```

---

## 6. Modeling, Survival & Statistical Helpers

### 6.1 Landmark Kaplan-Meier & Cox PH Survival Wrapper (`lifelines`)

Restarting the clock at `LANDMARK` avoids immortal-time bias. `CoxModel` wraps `CoxPHFitter` around an sklearn `ColumnTransformer` to output horizon reach probabilities `P(reach N within H days)`.

**Source:** [`Disengagement/SC_disengagement.ipynb`](../../Disengagement/SC_disengagement.ipynb) (Cells 8–9 & 18; identical copy in [`Churn%20Analysis/reference%20code/SC_disengagement.ipynb`](../../Churn%20Analysis/reference%20code/SC_disengagement.ipynb))

```python
import pandas as pd
from lifelines import CoxPHFitter, KaplanMeierFitter
from lifelines.statistics import multivariate_logrank_test

# 1. Landmark Kaplan-Meier retention (restarts clock at LANDMARK day to prevent immortal-time bias)
LANDMARK = 30
lm = summary[(summary["churn_days"] > LANDMARK) & summary[f"added_seat_{LANDMARK}d"].notna()].copy()
lm["days_from_landmark"] = lm["churn_days"] - LANDMARK

kmf = KaplanMeierFitter()
for grp, g in lm.groupby(f"added_seat_{LANDMARK}d"):
    kmf.fit(g["days_from_landmark"], event_observed=g["churn_event"], label=str(grp))
    # 95% CI survival estimate at day 365:
    ci = kmf.confidence_interval_survival_function_.asof(365)

lr = multivariate_logrank_test(lm["days_from_landmark"], lm[f"added_seat_{LANDMARK}d"], lm["churn_event"])

# 2. Cox PH wrapper returning horizon reach probability 1 - S(H)
class CoxModel:
    def __init__(self, make_pre, features, penalizer=0.05):
        self.make_pre, self.features, self.penalizer = make_pre, features, penalizer

    def fit(self, df):
        self.pre = self.make_pre().fit(df[self.features])
        X = pd.DataFrame(self.pre.transform(df[self.features]), columns=self.pre.get_feature_names_out())
        X["duration"], X["event"] = df["duration"].to_numpy(), df["event"].to_numpy()
        self.cph = CoxPHFitter(penalizer=self.penalizer).fit(X, "duration", "event")
        return self

    def predict_reach(self, df, H=365):
        X = pd.DataFrame(self.pre.transform(df[self.features]), columns=self.pre.get_feature_names_out())
        return 1 - self.cph.predict_survival_function(X, times=[H]).iloc[0].to_numpy()
```

### 6.2 Expanding-Window Backtest, LightGBM / XGBoost & Unified SHAP Contributions

Time-ordered inner folds prevent lookahead leakage; `top_hits()` splits boundary ties pro-rata for fair top-K capture comparisons; `contributions()` returns per-client original-feature attributions for both `LogisticRegression` and tree models (`LightGBM`, `XGBoost`, `RandomForest`).

**Source:** [`client_growth_project/work/early_signal_prediction/esp_models.py`](../../client_growth_project/work/early_signal_prediction/esp_models.py#L66-L70), [L122-L129](../../client_growth_project/work/early_signal_prediction/esp_models.py#L122-L129), [L253-L270](../../client_growth_project/work/early_signal_prediction/esp_models.py#L253-L270)

```python
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

def inner_folds(years):
    """Time-ordered folds inside training years: train on years < y, validate on year y."""
    ys = sorted(set(years))
    return [(np.where(years < y)[0], np.where(years == y)[0]) for y in ys[1:]]

def top_hits(y, p, n_top):
    """Expected positives in top n_top scores; ties at cutoff share remaining slots pro-rata."""
    y, p = np.asarray(y), np.asarray(p)
    cut = np.sort(p)[::-1][n_top - 1]
    above, tied = p > cut, p == cut
    return float(y[above].sum() + y[tied].sum() * (n_top - above.sum()) / tied.sum())

def contributions(model, X: pd.DataFrame) -> pd.DataFrame:
    """Per-row contribution by original feature: coef * Z for LogisticRegression, TreeSHAP for trees."""
    pre, est = model.named_steps["pre"], model.named_steps["est"]
    Z = pre.transform(X)
    names = pre.get_feature_names_out()
    if isinstance(est, LogisticRegression):
        C = Z * est.coef_[0]
    else:
        import shap
        sv = shap.TreeExplainer(est).shap_values(Z)
        C = sv[1] if isinstance(sv, list) else (sv[:, :, 1] if np.ndim(sv) == 3 else sv)
    orig = [n.split("__", 1)[1] for n in names]
    base_names = [
        next((c for c in sorted(X.columns, key=len, reverse=True) if n == c or n.startswith(c + "_")), n)
        for n in orig
    ]
    return pd.DataFrame(C, index=X.index, columns=names).T.groupby(base_names).sum().T
```

### 6.3 Fractional Logit, Exact Percentage-Point Attribution & Client-Cluster Bootstrap

Fits L2 logistic regression directly to a continuous `[0, 1]` proportion (e.g., 3-month seat-churn share), converts log-odds TreeSHAP / linear contributions onto an exact additive probability scale (`sum(c) == p - p0`), and computes client-level bootstrap CIs across repeated monthly snapshots.

**Sources:** [`Churn Analysis/churn_analysis_raw.ipynb`](../../Churn%20Analysis/churn_analysis_raw.ipynb) (Cell 74, L1452–1532; Cell 68, L1095–1126) · [`Churn Analysis/client_growth_5plus.ipynb`](../../Churn%20Analysis/client_growth_5plus.ipynb) (Cell 11, L339–363)

```python
import numpy as np
from sklearn.linear_model import LogisticRegression

def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))

def fit_fractional_logit(Z: np.ndarray, y: np.ndarray, C: float = 1.0) -> LogisticRegression:
    """Quasi-binomial fractional logit in sklearn for continuous y in [0, 1]."""
    n = len(y)
    return LogisticRegression(C=C, max_iter=2000).fit(
        np.vstack([Z, Z]),
        np.r_[np.ones(n), np.zeros(n)],
        sample_weight=np.r_[y, 1.0 - y],
    )

def to_points(raw_log_odds: np.ndarray, base_log_odds: float):
    """Exact secant scaling from log-odds SHAP/linear contributions to additive percentage points."""
    tot = raw_log_odds.sum(axis=1)
    p, p0 = sigmoid(base_log_odds + tot), sigmoid(base_log_odds)
    small = np.abs(tot) < 1e-9
    k = np.where(small, p0 * (1 - p0), (p - p0) / np.where(small, 1.0, tot))
    return p, np.full(len(p), p0), raw_log_odds * k[:, None]

def client_bootstrap_rr(client_ids, y, flag, n_boot=500, seed=42):
    """Vectorized O(clients x n_boot) Poisson client-cluster bootstrap for relative risk."""
    rng = np.random.default_rng(seed)
    clients, cidx = np.unique(np.asarray(client_ids), return_inverse=True)
    W = rng.poisson(1.0, size=(n_boot, len(clients)))
    ny = np.bincount(cidx, weights=y, minlength=len(clients))
    nn = np.bincount(cidx, minlength=len(clients)).astype(float)
    fy = np.bincount(cidx, weights=y * flag, minlength=len(clients))
    fn = np.bincount(cidx, weights=flag.astype(float), minlength=len(clients))
    rr = ((W @ fy) / (W @ fn)) / ((W @ ny) / (W @ nn))
    return float(np.nanpercentile(rr, 2.5)), float(np.nanpercentile(rr, 97.5))
```

### 6.4 Regularized Propensity Scoring & Weighted Gower Lookalike Matching (`ICP` & `Client Propensity`)

> **Note:** Both `Client Propensity/run_pipeline.py` and `ICP/run_pipeline.py` import a top-level `config` module via `sys.path`. Run them in separate Python processes rather than importing both in one session.

**Sources:** [`ICP/icp_pipeline/step5_models_lookalikes.py`](../../ICP/icp_pipeline/step5_models_lookalikes.py#L356-L521) · [`ICP/run_pipeline.py`](../../ICP/run_pipeline.py) · [`Client Propensity/run_pipeline.py`](../../Client%20Propensity/run_pipeline.py)

```python
import sys
from pathlib import Path

# ICP Analytics: full pipeline + missing-safe weighted Gower lookalike matcher
sys.path.insert(0, str(Path("ICP").resolve()))
import config as icp_config
from icp_pipeline.step5_models_lookalikes import compute_gower_lookalikes
from run_pipeline import run_all as run_icp

res = run_icp(write_excel=True, write_json=True)

# Direct call to Gower lookalike scoring (returns score [0-100], tier, n_shared_traits, matching_traits, top3_twins)
lk = compute_gower_lookalikes(
    candidates=cur_1_3,
    winners=win_13_5,
    weight_spec=icp_config.LOOKALIKE_WEIGHTS_1_3,
    months_col="months_to_5",
    prefix="lookalike_5plus",
    top_k=5,
    min_shared_core=3,
)
```

```python
# Client Propensity (in a separate Python process): score a hypothetical new client
import sys
from pathlib import Path

sys.path.insert(0, str(Path("Client Propensity").resolve()))
from run_pipeline import run_all as run_propensity

res_p = run_propensity(write_excel=True, write_extract=True)
res_p["propensity"]["scorer"].score(
    "Technology", region="US", start_dept="Software Development", launch_size=3
)
```

### 6.5 Statistical & Lean Six Sigma Helpers (`stats_helpers.py`)

Independent `scipy`/`numpy` calculators paired with Excel-2007-compatible formula templates (`WILSON_LO`, `WILSON_HI`).

**Source:** [`client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py`](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py#L14-L122)

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("client_growth_project/.claude/skills/cs-data-analytics/scripts").resolve()))
import stats_helpers as st

lo, hi = st.wilson_ci(k=18, n=120)                         # 95% Wilson score CI
z_res = st.two_proportion_test(18, 120, 9, 110)            # {"p1", "p2", "diff", "z", "p_value"}
chi = st.chi_square([[18, 102], [9, 101]])                 # {"chi2", "p_value", "dof", "cells_expected_below_5"}
cmp = st.compare_means(group_a, group_b)                   # Welch t-test + Mann-Whitney U
imr = st.imr_limits(monthly_series)                        # centre, mr_bar, ucl, lcl, out_of_control_idx, run_of_8
cap = st.capability(values, lsl=0, usl=10)                 # Cp / Cpk
n_req = st.min_sample_for_proportion(p=0.5, margin=0.05)   # 385
# Excel formula templates: st.WILSON_LO.format(k="C{r}", n="B{r}")
```

---

## 7. NLP, Embeddings & LLM Helpers

### 7.1 News Event Classification & MPNet Confidence Arbitration (`cloudstaff_dev.signals.news`)

**Sources:** [`src/cloudstaff_dev/signals/news/classify.py`](../../src/cloudstaff_dev/signals/news/classify.py#L146-L190) · [`src/cloudstaff_dev/signals/news/nlp.py`](../../src/cloudstaff_dev/signals/news/nlp.py#L683-L766)

```python
from cloudstaff_dev.common.company_keys import core_name, name_pattern
from cloudstaff_dev.signals.news.classify import OTHER, classify, split_layoffs
from cloudstaff_dev.signals.news.nlp import EventClassifier, combine_event, mask_name

title = "Acme Care acquires three regional clinics in expansion push"
summary = "The acquisition adds 120 beds across northern regions."

# 1. Keyword rules (returns category or None for SEO profile pages to drop)
rule_cat = classify(title, summary)                        # "M&A"

# 2. MPNet headline classifier (masks company name -> "Acme"; cached in paths.MODELS)
masked = mask_name(title, [name_pattern(core_name("Acme Care Ltd"))])
clf = EventClassifier()
probs = clf.probs([masked])[0]

# 3. Combine rules + classifier -> (category, basis, confidence: "high"|"medium"|"low"|"")
cat, basis, conf = combine_event(rule_cat, probs, other=OTHER)
cat = split_layoffs(cat, title)                            # splits job-cut Restructuring -> "Layoffs"
```

### 7.2 Local Ollama / Qwen Structured-JSON Client (`qwen_client.py`)

Zero-dependency (stdlib-only) local Ollama wrapper built for CPU-only Windows machines with PII-sensitive text (resumes, UB notes, tickets). Includes SHA256 JSONL caching, retries, and `think=False` auto-fallback.

**Source:** [`Client Extraction (CS Jobs)/qwen_client.py`](../../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py#L47-L185)

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("Client Extraction (CS Jobs)").resolve()))
from qwen_client import QwenClient, QwenConfig

cfg = QwenConfig(
    model="qwen3.5:4b",
    host="http://localhost:11434",
    num_ctx=4096,
    temperature=0,
    seed=7,
    think=False,                             # skips slow CPU reasoning tokens; auto-drops if unsupported
    cache_path="data/qwen_cache.jsonl",      # SHA256-keyed append-only cache
)
client = QwenClient(cfg)
client.check()                               # verifies /api/tags & model availability

schema = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["category", "confidence", "reason"],
}
results = client.map(
    rows,                                    # list[dict] or list[str]
    prompt="Classify this text: {NoteText}",
    system="Return JSON matching the schema.",
    schema=schema,
    on_error="record",                       # stores failures in r.error instead of aborting batch
)
# Each r in results: r.ok, r.data (parsed dict), r.cached, r.seconds, r.error
```

### 7.3 Incremental Embedding Cache + BERTopic (UMAP/HDBSCAN) + Outlier Mini-Themes

Computes normalized `all-MiniLM-L6-v2` embeddings once per unique note hash, clusters reproducibly via BERTopic with precomputed embeddings, and groups HDBSCAN `-1` outliers via cosine agglomerative clustering.

**Source:** [`reference_code/UB Reason categorizing/ub_reason_categorization.ipynb`](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb) (Cells 20, 22, 28)

```python
import numpy as np
from bertopic import BERTopic
from hdbscan import HDBSCAN
from sentence_transformers import SentenceTransformer
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import CountVectorizer
from umap import UMAP

def get_embeddings(texts, keys, model_name, cache_path):
    """Hash-keyed incremental .npz embedding cache (only encodes unseen note keys)."""
    have = {}
    if cache_path.exists():
        z = np.load(cache_path, allow_pickle=False)
        have = dict(zip(z["keys"].tolist(), z["vectors"]))
    todo = [(k, t) for k, t in zip(keys, texts) if k not in have]
    if todo:
        vecs = SentenceTransformer(model_name).encode(
            [t for _, t in todo], batch_size=64, normalize_embeddings=True, show_progress_bar=False
        )
        have.update({k: v for (k, _), v in zip(todo, vecs)})
        np.savez(cache_path, keys=np.array(list(have.keys())), vectors=np.vstack(list(have.values())))
    return np.vstack([have[k] for k in keys])

# Reproducible BERTopic on precomputed embeddings
topic_model = BERTopic(
    embedding_model=None,
    umap_model=UMAP(n_neighbors=15, n_components=5, min_dist=0.0, metric="cosine", random_state=42),
    hdbscan_model=HDBSCAN(min_cluster_size=10, min_samples=5, metric="euclidean",
                          cluster_selection_method="eom", prediction_data=True),
    vectorizer_model=CountVectorizer(ngram_range=(1, 3), min_df=2),
    calculate_probabilities=False,
    verbose=False,
)
topics, _ = topic_model.fit_transform(docs, embeddings=E)

# Group HDBSCAN -1 outliers into cosine mini-themes
outlier_labels = AgglomerativeClustering(
    n_clusters=None, metric="cosine", linkage="average", distance_threshold=0.35
).fit(E[outlier_idx]).labels_
```

### 7.4 Strict Batch LLM Response Validator (`validate_response.py`)

Validates batch classification JSON arrays against the request payload and approved taxonomy (exact fields, no duplicate/unknown/missing `note_key`, approved primary/subcategory/secondary codes, no primary repeated in secondary, `UNKNOWN` consistency, confidence in `[0, 1]`, bool `review_required`, string `evidence`).

**Source:** `reference_code/UB Reason categorizing/artifacts/llm/classification/validate_response.py` (L9–L52, gitignored local artifact)

```powershell
# Exits 0 with category counts on pass, or prints PROBLEMS and exits 1
.venv\Scripts\python.exe -I "reference_code/UB Reason categorizing/artifacts/llm/classification/validate_response.py" path\to\batch.request.json
```

---

## 8. Dashboards, Excel Automation & Verification

### 8.1 Building & Headless-Checking Cloudstaff HTML Dashboards

All Cloudstaff single-file dashboards inject three exact-once markers (`/*__TOKENS__*/`, `<!--__LOGO__-->`, `/*__DATA__*/`) plus `__TITLE__` using `allow_nan=False` and `</` escaping, and verify zero JS/console errors across every `data-page` view via headless Chrome/Edge.

**Sources:** [`src/cloudstaff_dev/dashboards/build.py`](../../src/cloudstaff_dev/dashboards/build.py) · [`.claude/skills/cs-dashboard/scripts/build_dashboard.py`](../../.claude/skills/cs-dashboard/scripts/build_dashboard.py) · [`.claude/skills/cs-dashboard/scripts/check_page.py`](../../.claude/skills/cs-dashboard/scripts/check_page.py)

```powershell
# Marketing Intelligence dashboards (validates JSON schema, merges industry_trends.json for lead_grades, runs check_page.py)
.venv\Scripts\python.exe -m cloudstaff_dev.dashboards.build lead_grades --list apollo_emea --check
.venv\Scripts\python.exe -m cloudstaff_dev.dashboards.build account_priority --check

# Generic cs-dashboard skill builder (ICP, Churn Analysis, Lickimat, new dashboards)
.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\build_dashboard.py `
    --template ICP\dashboard\dashboard_template.html `
    --data "path\to\dashboard_data.json" `
    --out "path\to\{date}_Dashboard.html"

# Headless Chrome/Edge verification (all data-page views must print "errors: []")
.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\check_page.py "path\to\dashboard.html"
.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\check_page.py "path\to\dashboard.html" --page overview --screenshot preview.png --height 2400
```

**Strict JSON sanitizer before writing dashboard data:**

**Source:** [`Marketing Intelligence/account_priority/format_priority_data.ipynb`](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb) (Cell 78) · [`src/cloudstaff_dev/dashboards/build.py`](../../src/cloudstaff_dev/dashboards/build.py#L86)

```python
import json, pandas as pd

def json_value(v):
    """Convert pandas/numpy/Timestamp values to strict JSON (pair with allow_nan=False)."""
    if isinstance(v, (list, dict, str)):
        return v
    if v is None or pd.isna(v):
        return None
    if isinstance(v, pd.Timestamp):
        return v.strftime("%Y-%m-%d")
    return v.item() if hasattr(v, "item") else v

# Safe <script> embedding
payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
```

### 8.2 Formula-Driven, 8-Gate QA Excel Workbooks & Headless Recalculation (`cs_xl.py`, `recalc.py`)

Builds Cloudstaff-branded, formula-driven workbooks with lossless `Raw Data` named ranges, live `num()` narrative formulas, 2-pass LibreOffice / Excel COM / xlwings recalculation, and automated 8-gate QA (`PASS` / `PASS WITH WARNINGS` / `_DRAFT-QA-FAILED.xlsx`).

**Sources:** [`client_growth_project/.claude/skills/cs-data-analytics/scripts/cs_xl.py`](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/cs_xl.py) · [`recalc.py`](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/recalc.py) · [`example_build.py`](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/example_build.py#L22-L82)

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("client_growth_project/.claude/skills/cs-data-analytics/scripts").resolve()))
from cs_xl import CSWorkbook, const, num
from profile_data import load_source, row_issues
from recalc import excel_finalize, recalc_copy

df, meta = load_source("data/raw/source.csv")
issues = row_issues(df, required=["Client ID", "Region", "Seats"], numeric=["Seats"])

wb = CSWorkbook("Quarterly Analysis", prepared_by="Analytics Team",
                requested_by="Leadership", period="Jan - Aug 2026")
wb.add_raw_data(df, meta, issues=issues, include=["Y"] * len(df), required=["Client ID", "Region", "Seats"])
sh = wb.add_tab("Analysis", explanation=f"Rate was {num('Summary!$B$6', '0.0%')} ({const('95%')} CI).")
sh.add_table("summary_tbl", "By Region", cols, rows, expected=expected_pandas)

# Runs 2-pass recalc + 8 QA gates automatically
qa_result = wb.save("outputs/excel/2026-10-10_Quarterly_Analysis.xlsx")

# Standalone headless recalculation (LibreOffice -> Excel COM -> xlwings)
recalc_path = recalc_copy("outputs/excel/2026-10-10_Quarterly_Analysis.xlsx")
```

### 8.3 Human-in-the-Loop Review Excel Writer (`write_book`)

Writes multi-sheet review workbooks with dark-blue headers, yellow reviewer input columns, Excel dropdown validation, auto-fitted column widths, freeze panes, autofilter, timestamped backups, and friendly `PermissionError` handling when open in Excel.

**Source:** [`Client Extraction (CS Jobs)/competitor_client_extraction.ipynb`](../../Client%20Extraction%20%28CS%20Jobs%29/competitor_client_extraction.ipynb) (Cell 6, L363–417)

```python
import shutil
from datetime import datetime
from pathlib import Path
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

HEADER_FILL = PatternFill("solid", start_color="1F3864")
ADDED_FILL = PatternFill("solid", start_color="2E75B6")
INPUT_FILL = PatternFill("solid", start_color="FFFF00")
BODY_FONT = Font(name="Arial", size=10)
TOP, WRAP_TOP = Alignment(vertical="top"), Alignment(vertical="top", wrap_text=True)

def write_book(path, sheets, inputs=(), highlight=None, dropdowns=None, backup=False):
    """Write {sheet_name: DataFrame} with yellow input columns, dropdowns, autofilter, and backups."""
    path, highlight, dropdowns = Path(path), highlight or {}, dropdowns or {}
    if backup and path.exists():
        bdir = path.parent / "backups"
        bdir.mkdir(exist_ok=True)
        shutil.copy2(path, bdir / f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}{path.suffix}")
    try:
        with pd.ExcelWriter(path, engine="openpyxl") as xw:
            for name, frame in sheets.items():
                frame.to_excel(xw, sheet_name=name, index=False)
            for ws in xw.book.worksheets:
                name, frame = ws.title, sheets[ws.title]
                align = WRAP_TOP if name == "Read Me" else TOP
                for row in ws.iter_rows():
                    for cell in row:
                        cell.font = BODY_FONT
                        if cell.row > 1:
                            cell.alignment = align
                for j, col in enumerate(frame.columns, start=1):
                    h = ws.cell(row=1, column=j)
                    h.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
                    h.fill = ADDED_FILL if col in highlight.get(name, ()) else HEADER_FILL
                    letter = get_column_letter(j)
                    if col in inputs:
                        h.fill, h.font = INPUT_FILL, Font(name="Arial", size=10, bold=True)
                        for r in range(2, ws.max_row + 1):
                            ws.cell(row=r, column=j).fill = INPUT_FILL
                    if col in dropdowns and ws.max_row >= 2:
                        dv = DataValidation(type="list", formula1='"' + ",".join(dropdowns[col]) + '"',
                                            allow_blank=True, showErrorMessage=False)
                        ws.add_data_validation(dv)
                        dv.add(f"{letter}2:{letter}{ws.max_row}")
                    width = max([len(str(col))] + [len(str(v)) for v in frame[col].head(500)]) if len(frame) else len(col)
                    ws.column_dimensions[letter].width = min(max(width + 2, 10), 70)
                if name == "Read Me":
                    ws.column_dimensions["A"].width = 140
                else:
                    ws.freeze_panes = "A2"
                    ws.auto_filter.ref = ws.dimensions
    except PermissionError:
        raise PermissionError(f"Can't write {path.name}: close it in Excel, then retry.") from None
```

### 8.4 Test Suite & Offline Evaluation Commands

**Sources:** [`tests/`](../../tests/) · [`News Scraper/eval/`](../../News%20Scraper/eval/)

```powershell
# Full unit test suite (57 tests, stdlib unittest, zero network/DB dependencies)
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v

# ICP pipeline invariants only
.venv\Scripts\python.exe -m unittest tests.test_icp_pipeline -v

# News Scraper offline evaluation harnesses
.venv\Scripts\python.exe "News Scraper\eval\eval_events.py"
.venv\Scripts\python.exe "News Scraper\eval\eval_identity.py" --show errors
```
