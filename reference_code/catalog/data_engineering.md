# Cloudstaff Dev — Data Engineering & Pipelines Catalog

> **Audience:** Engineers, analysts, and coding agents building or maintaining pipelines in `cloudstaff_dev`.
> **Scope:** Shared `src/cloudstaff_dev/` package architecture, project ETL/prep pipelines, entity matching/scraping/caching/overrides, dashboard & Excel report builders, and testing/QA suites.
> **Companion Doc:** See [data_sources.md](data_sources.md) for storage roots, internal/external source schemas, `.env` keys, SQLite tables, and cross-project lineage.

## Contents

- [1. Shared Package Architecture (`src/cloudstaff_dev/`)](#1-shared-package-architecture-srccloudstaff_dev)
- [2. Project ETL & Data-Prep Pipelines](#2-project-etl--data-prep-pipelines)
- [3. Entity Matching, Scraping, Caching & Overrides](#3-entity-matching-scraping-caching--overrides)
- [4. Dashboard & Report Builders](#4-dashboard--report-builders)
- [5. Testing, QA & Verification Suites](#5-testing-qa--verification-suites)

---

## 1. Shared Package Architecture (`src/cloudstaff_dev/`)

Packaged via [pyproject.toml](../../pyproject.toml) (`cloudstaff-dev` v0.1.0, Python `>=3.12`, `uv_build`). Running `uv sync` installs 4 default dependency groups (`dev`, `client-growth`, `nlp`, `browser`); headless Chromium must be installed once separately via `.venv\Scripts\python.exe -m playwright install chromium` (see root [README.md](../../README.md)). On Windows, always invoke `.venv\Scripts\python.exe` directly.

> **Note on top-level `data_engineering/`:** Houses the Python rebuilds of 10 Churn/Ops Excel workbooks ([CATALOG.md](../../data_engineering/CATALOG.md)) and the HubSpot email threading, PII scrubbing, labelling UI, explorer, and Tier-1 ML pipeline ([hubspot/HANDOFF.md](../../data_engineering/hubspot/HANDOFF.md), [DB_BACKFILL_PLAN.md](../../data_engineering/hubspot/DB_BACKFILL_PLAN.md)). Shared installable package code (including `cloudstaff_dev.hubspot_db`) lives in `src/cloudstaff_dev/`.

### 1.1 `common/` — Shared Platform Primitives

| Module | Key Public API | Purpose |
|---|---|---|
| [paths.py](../../src/cloudstaff_dev/common/paths.py) | `PROJECTS`, `LOCAL`, `SHARED_DATA`, `REGISTERS`, `MODELS`, `MI*`, `COMPETITOR_MAP`, `lead_list()`, `add_list_args()`, `resolve_list_args()`, `newest()`, `staff_report()`, `ensure()` | Single source of truth for external storage layout and newest-file lookup. |
| [env.py](../../src/cloudstaff_dev/common/env.py) | `read_env()`, `get(name)` | Reads secrets from env vars first, falling back to repo-root `.env`. |
| [company_keys.py](../../src/cloudstaff_dev/common/company_keys.py) | `name_key()`, `core_name()`, `clean_name()`, `root_domain()`, `ch_number()`, `name_pattern()`, `not_english()`, `split_renamed()` | Canonical company name, domain, rename-split, and 8-char Companies House normalisation. |
| [industry.py](../../src/cloudstaff_dev/common/industry.py) | `classify()`, `classify_frame()`, `unrecognised()`, `INDUSTRY_GROUPS`, `INDUSTRY_SECTOR`, `INDUSTRY_MAP`, `ROLLUP_MAP`, `GROUPS` | Import-validated 18-group / 6-sector taxonomy backed by [industry_mapping.csv](../../references/mystaff_industry/industry_mapping.csv). |
| [jp_titles.py](../../src/cloudstaff_dev/common/jp_titles.py) | `TYPO_FIXES`, `fix_typos()`, `strip_seniority()`, `strip_title()`, `backfill_jp()` | Staff Central JP Title/Category cleaning and strict conflict-blocking cascade backfill. |
| [roles.py](../../src/cloudstaff_dev/common/roles.py) | `RoleMatcher`, `catalogue()`, `clean_title()` | Matches job postings to Staff Central JP titles via on-site regex + `all-MiniLM-L6-v2` cosine similarity (`>=0.80` `we fill`, `0.62–0.80` `possible`). |

**Legacy compatibility shims (use `cloudstaff_dev.common.*` in all new code):**
- [reference_code/company_keys.py](../../reference_code/company_keys.py) → `cloudstaff_dev.common.company_keys`
- [reference_code/JP_titles_cat_cleaning/jp_titles.py](../../reference_code/JP_titles_cat_cleaning/jp_titles.py) → `cloudstaff_dev.common.jp_titles`
- [references/mystaff_industry/mystaff_industry.py](../../references/mystaff_industry/mystaff_industry.py) → `cloudstaff_dev.common.industry`

### 1.2 `signals/` — News, Careers, Registers & Segment Collection

Full technical guide: [News Scraper/README.md](../../News%20Scraper/README.md) (code migrated into `src/cloudstaff_dev/signals/` on 26 Nov 2026).

| Submodule | Key Public API / Role |
|---|---|
| [signals/\_\_main\_\_.py](../../src/cloudstaff_dev/signals/__main__.py) | Unified CLI (`run`, `profile`, `read`, `export`, `jobs`, `filings`, `testset`, `nlp`, `segment`). |
| [signals/http.py](../../src/cloudstaff_dev/signals/http.py) | Thread-safe `RateLimiter`, serial locking (GDELT), exponential backoff, `Retry-After`, `reason()`, `tidy_status()`. |
| [signals/store.py](../../src/cloudstaff_dev/signals/store.py) | WAL-mode SQLite `Store` managing core + segment tables, schema migrations, dedupe keys, and coverage spans. |
| [signals/profile.py](../../src/cloudstaff_dev/signals/profile.py) | Builds 30-day company website identity cards (home + `/about`, JSON-LD `Organization`, distinctive `keywords()`). |
| [signals/identity.py](../../src/cloudstaff_dev/signals/identity.py) | Canonical company-article disambiguation (`Identity`, `judge()`, `entity_check()`, `auto_ambiguous()`, `common_name_flips()`, `features()`). |
| [signals/news/](../../src/cloudstaff_dev/signals/news/pipeline.py) | [sources.py](../../src/cloudstaff_dev/signals/news/sources.py) (Google/Bing/GDELT/newsroom), [classify.py](../../src/cloudstaff_dev/signals/news/classify.py) (regex + `split_layoffs()`), [event_examples.py](../../src/cloudstaff_dev/signals/news/event_examples.py), [nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py) (spaCy, MiniLM, DeBERTa, SetFit, mpnet `EventClassifier`), [pipeline.py](../../src/cloudstaff_dev/signals/news/pipeline.py), [check_sheet.py](../../src/cloudstaff_dev/signals/news/check_sheet.py), [testset.py](../../src/cloudstaff_dev/signals/news/testset.py). |
| [signals/reader/](../../src/cloudstaff_dev/signals/reader/reader.py) | [reader.py](../../src/cloudstaff_dev/signals/reader/reader.py) (`read_article`, `ReadResult`), [fetch.py](../../src/cloudstaff_dev/signals/reader/fetch.py) (robots.txt), [extract.py](../../src/cloudstaff_dev/signals/reader/extract.py) (3-tier HTML extractor + location metadata), [google_news.py](../../src/cloudstaff_dev/signals/reader/google_news.py), [\_\_main\_\_.py](../../src/cloudstaff_dev/signals/reader/__main__.py). |
| [signals/jobs/](../../src/cloudstaff_dev/signals/jobs/careers.py) | [careers.py](../../src/cloudstaff_dev/signals/jobs/careers.py) (16 ATS feeds + schema.org `JobPosting` + Playwright fallback + hiring spike detector), [adzuna.py](../../src/cloudstaff_dev/signals/jobs/adzuna.py) (isolated 14-day UK trial script). |
| [signals/registers/](../../src/cloudstaff_dev/signals/registers/filings.py) | [filings.py](../../src/cloudstaff_dev/signals/registers/filings.py) (AU ASIC + UK CH + Gazette), [cqc.py](../../src/cloudstaff_dev/signals/registers/cqc.py) (England CQC `.ods`), [contracts.py](../../src/cloudstaff_dev/signals/registers/contracts.py) (UK Find a Tender OCDS), [ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py) (PSC graph + Charity Commission + web footers), [officers.py](../../src/cloudstaff_dev/signals/registers/officers.py) (CH REST API). |
| [signals/segments/](../../src/cloudstaff_dev/signals/segments/segment.py) | [sectors.py](../../src/cloudstaff_dev/signals/segments/sectors.py) (18 groups × 8 countries × 9 themes), [relevance.py](../../src/cloudstaff_dev/signals/segments/relevance.py) (`RegionScorer`, `IndustryScorer`), [segment.py](../../src/cloudstaff_dev/signals/segments/segment.py) (segment scrape/read/export + `industry_trend.csv`), [segment_sources.csv](../../src/cloudstaff_dev/signals/segments/segment_sources.csv). |

### 1.3 `leads/`, `scoring/` & `dashboards/`

Authoritative docs: [Marketing Intelligence/lead_grading/README.md](../../Marketing%20Intelligence/lead_grading/README.md), [Marketing Intelligence/account_priority/PIPELINE.md](../../Marketing%20Intelligence/account_priority/PIPELINE.md), [BUILD_DASHBOARD.md](../../Marketing%20Intelligence/account_priority/BUILD_DASHBOARD.md).

| Subpackage | Modules & Key Public API |
|---|---|
| **`leads/`** | [\_\_main\_\_.py](../../src/cloudstaff_dev/leads/__main__.py) (subprocess step runner: `run`, `grade`, `build`, `trends`, `lists`), [config.py](../../src/cloudstaff_dev/leads/config.py) (`LeadList`, `L`, `use()`, `available()`), [rules.py](../../src/cloudstaff_dev/leads/rules.py) (lead scoring weights, `NEW_EVENT_STRENGTH`, `CONFIDENCE_FACTOR`, `REGISTER_SCORED`), [helpers.py](../../src/cloudstaff_dev/leads/helpers.py), [prepare.py](../../src/cloudstaff_dev/leads/prepare.py) (Apollo dedupe → `companies.csv`/`parents.csv`), [apollo.py](../../src/cloudstaff_dev/leads/apollo.py) (Step 1), [internal.py](../../src/cloudstaff_dev/leads/internal.py) (Step 2: Account Priority + Propensity + trend joins), [collected.py](../../src/cloudstaff_dev/leads/collected.py) (Step 3), [events.py](../../src/cloudstaff_dev/leads/events.py) (Step 3a: compounding, `target_check`, competitor CVs), [enrich.py](../../src/cloudstaff_dev/leads/enrich.py) (Step 3b: service lines, `RoleMatcher`, registers, CQC, subsectors, ownership, officers), [grade.py](../../src/cloudstaff_dev/leads/grade.py) (Step 4: gates, scoring, Tier-3 floor, chips), [export.py](../../src/cloudstaff_dev/leads/export.py) (Step 5: 5-tab `.xlsx` + `.json`), [pipeline.py](../../src/cloudstaff_dev/leads/pipeline.py) (orchestrator + QA assertions), [people_news.py](../../src/cloudstaff_dev/leads/people_news.py) (contact/owner news quotes), [industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py) (monthly UK CH + PSC trends). |
| **`scoring/`** | [priority.py](../../src/cloudstaff_dev/scoring/priority.py) — 5 profiles (`workbook`, `dashboard_reference`, `dashboard`, `dashboard_v2`, live `dashboard_v3` = `SCORING`); `score_account()`, `score_accounts()`, `known_mean_fill()`, `act_now_bonus()`, `percentile_tier()`, `tiers()`, `xl_round()`. |
| **`dashboards/`** | [build.py](../../src/cloudstaff_dev/dashboards/build.py) (`lead_grades`, `account_priority`, schema validators, `--check`), [templates/account_priority.html](../../src/cloudstaff_dev/dashboards/templates/account_priority.html), [templates/lead_grades.html](../../src/cloudstaff_dev/dashboards/templates/lead_grades.html). |

### 1.4 Unified CLI Entry Points

```powershell
# Lead lists (config-driven via Marketing Intelligence/lead_lists/<list>/list.toml)
.venv\Scripts\python.exe -m cloudstaff_dev.leads lists
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea [--from STEP] [--only a,b] [--skip a,b] [--download] [--dry-run]
.venv\Scripts\python.exe -m cloudstaff_dev.leads grade apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads build apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads trends [--download]
.venv\Scripts\python.exe -m cloudstaff_dev.leads.prepare --list apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.leads.people_news apollo_emea

# Signals (company mode, jobs, filings, NLP, testset, segment mode)
.venv\Scripts\python.exe -m cloudstaff_dev.signals run --companies FILE [--read-articles] [--mode auto|backfill|incremental]
.venv\Scripts\python.exe -m cloudstaff_dev.signals profile --companies FILE [--refresh]
.venv\Scripts\python.exe -m cloudstaff_dev.signals read [--max-per-company 10] [--min-match 0.6]
.venv\Scripts\python.exe -m cloudstaff_dev.signals jobs --companies FILE [--no-browser]
.venv\Scripts\python.exe -m cloudstaff_dev.signals filings --companies FILE --registers au,uk
.venv\Scripts\python.exe -m cloudstaff_dev.signals nlp run --scope company|segment|all --stages entities,events,embed,zeroshot
.venv\Scripts\python.exe -m cloudstaff_dev.signals nlp label|train ...
.venv\Scripts\python.exe -m cloudstaff_dev.signals export --lookback-days 180
.venv\Scripts\python.exe -m cloudstaff_dev.signals testset gather|sheet|score
.venv\Scripts\python.exe -m cloudstaff_dev.signals segment run|read|export|list
.venv\Scripts\python.exe -m cloudstaff_dev.signals.reader URL [URL ...] [--json] [--chars 600]
.venv\Scripts\python.exe -m cloudstaff_dev.signals.registers.{cqc|contracts|ownership|officers} --list apollo_emea
.venv\Scripts\python.exe -m cloudstaff_dev.signals.jobs.adzuna --list apollo_emea  # trial only

# Dashboards
.venv\Scripts\python.exe -m cloudstaff_dev.dashboards.build account_priority --check
.venv\Scripts\python.exe -m cloudstaff_dev.dashboards.build lead_grades --list apollo_emea --check
```

---

## 2. Project ETL & Data-Prep Pipelines

### 2.1 Client Propensity (`Client Propensity/mi_pipeline` + `client_size.py`)

Authoritative docs: [Client Propensity/DOCUMENTATION.md](../../Client%20Propensity/DOCUMENTATION.md) (model `propensity-v1.2`), [Client Propensity/README.md](../../Client%20Propensity/README.md).
Entry points: [run_pipeline.py](../../Client%20Propensity/run_pipeline.py) (`run_all(write_excel=..., write_extract=...)`), [client_size.py](../../Client%20Propensity/client_size.py) (run prior to `run_pipeline.py`), thin notebook [Client Propensity.ipynb](../../Client%20Propensity/Client%20Propensity.ipynb), single settings file [config.py](../../Client%20Propensity/config.py).

1. **Pre-step — [client_size.py](../../Client%20Propensity/client_size.py):** Parses free-text `Revenue` (FX-to-USD, geometric mean, `NOT_REVENUE` filter) and `Employees` from `YOGA_INPUTS/*-growth-opportunity-*.csv`, merges internal propensity & MyStaff (`common.industry.classify_frame`), writes `client_size_<date>.csv` and 4-sheet `clients_with_size_<date>.xlsx`.
2. **Step 1 — [step1_format.py](../../Client%20Propensity/mi_pipeline/step1_format.py):** Cached Excel reads (`_pipeline_cache/*.pkl`), type cleaners, Engagement/MyStaff/StaffCentral formatters, dashboard `cs_staff_current` override loader, and `client_size_*.csv` loader.
3. **Step 2 — [step2_merge.py](../../Client%20Propensity/mi_pipeline/step2_merge.py):** Learns 3-step majority-vote JP Category imputation (`JP Title` → normalized `Designation` → old `Department`), joins `role_group` by `CSID`, attaches industry/region via local [mappings.py](../../Client%20Propensity/mi_pipeline/mappings.py) *(not yet migrated to `common.industry`)*.
4. **Step 3 — [step3_features.py](../../Client%20Propensity/mi_pipeline/step3_features.py):** Builds event-driven daily headcount `timeline`, `summary`, zero-headcount `spells`, external `clients`, `branch`/`dept_entered`, propensity `accounts`, ex-CS `emp_band`, `seat_measures`, and 90-day `snapshot_features`.
5. **Step 4a & 4b — [step4_branching.py](../../Client%20Propensity/mi_pipeline/step4_branching.py) & [step4_propensity.py](../../Client%20Propensity/mi_pipeline/step4_propensity.py):** Branching transitions/KM/co-occurrence lift + regularized logistic regression models (`NewClientScorer`, `organic_client_list`, `prospect_profiles`, Apollo `prospect_profiles_by_size`).
6. **Step 5 & 5b — [step5_output.py](../../Client%20Propensity/mi_pipeline/step5_output.py) & [step5_extract.py](../../Client%20Propensity/mi_pipeline/step5_extract.py):** Writes 14-sheet `<as_of>_Client_Propensity_Scorecards.xlsx`, regenerates `references/staffcentral_jp_category/`, writes 8-sheet `<as_of>_Propensity_Extract.xlsx` + 4 CSVs, and copies them into `PROPENSITY_INPUTS`.

### 2.2 ICP Analytics (`ICP/icp_pipeline`, Steps 1–6)

Authoritative docs: [ICP/DOCUMENTATION.md](../../ICP/DOCUMENTATION.md) (`icp-v1.0`), [ICP/dashboard/README.md](../../ICP/dashboard/README.md).
Entry points: [ICP/run_pipeline.py](../../ICP/run_pipeline.py), [ICP/config.py](../../ICP/config.py), [ICP/ICP_Analytics.ipynb](../../ICP/ICP_Analytics.ipynb).

1. **Step 1 — [step1_load.py](../../ICP/icp_pipeline/step1_load.py):** Cached Excel reads, MyStaff formatter with automated industry alignment guard (`>=0.60`, fallback to `10052026`), strict 8-step external engagement cleaner (drops duplicate IDs, `CS*`/internal/test/Hub, `bench`, zero-day `start==end`, `end<start`, future starts), and AMER/APAC growth-opportunity `.xlsx` loader.
2. **Step 2 — [step2_enrich.py](../../ICP/icp_pipeline/step2_enrich.py):** Strips `JP-NN ` prefixes and runs `common.jp_titles.backfill_jp(min_support=2)`, runs `common.industry.classify_frame`, parses region/macro-region/custom division, and parses growth-opportunity size/revenue/strategic tier.
3. **Step 3 — [step3_cohorts.py](../../ICP/icp_pipeline/step3_cohorts.py):** Daily timeline, 30d held runs, 60d held band spells, churn spells, client master (audit-hardened ex-CS size setting `<=0` to `NaN`), replacement flags, leak-free point-in-time features, right-censored 6/12/18/24m cohorts (`cohort_1_3`, `cohort_5_9_clients`, `cohort_5_9_snaps`), and active scoring universes.
4. **Step 4 — [step4_profiles.py](../../ICP/icp_pipeline/step4_profiles.py):** Conversion matrix (Wilson 95% CIs), two-layer Core + researched-only Size ICP profiles (Fisher/chi-square), named winners, 5-dimension KM summary, 2/3-way combo discovery, and post-60d department expansion paths.
5. **Step 5 — [step5_models_lookalikes.py](../../ICP/icp_pipeline/step5_models_lookalikes.py):** 12 cohort×horizon LR (+ LightGBM benchmark) models gated at `>=15` positives + missing-safe Weighted Gower Lookalike Matcher + `combined_icp_index`.
6. **Step 6 — [step6_outputs.py](../../ICP/icp_pipeline/step6_outputs.py):** Writes 16-sheet `<as_of>_ICP_Analytics_Workbook.xlsx` and strict `allow_nan=False` `<as_of>_icp_dashboard_data.json`.

> **Cross-pipeline import caution:** Both `Client Propensity/run_pipeline.py` and `ICP/run_pipeline.py` import a top-level `config` module via `sys.path.insert`; do not import both in the same Python process.

### 2.3 Marketing Intelligence (Account Priority, Lead Lists & Archive)

Authoritative docs: [Marketing Intelligence/README.md](../../Marketing%20Intelligence/README.md), [PIPELINE.md](../../Marketing%20Intelligence/account_priority/PIPELINE.md), [BUSINESS_RULES.md](../../Marketing%20Intelligence/account_priority/BUSINESS_RULES.md), [FIT_CARD_GUIDE.md](../../Marketing%20Intelligence/account_priority/FIT_CARD_GUIDE.md), [lead_grading/README.md](../../Marketing%20Intelligence/lead_grading/README.md), [apollo_emea/COLLECTING.md](../../Marketing%20Intelligence/lead_lists/apollo_emea/COLLECTING.md).

- **Account Priority Pipeline ([format_priority_data.ipynb](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb), v0.4, 87 cells):** 12 modular stages (`extract` → `standardize` → `match` [CRM ID → unique domain → domain+name] → `merge` [Organic Growth survivorship vs New Logo] → `conform` → `dq` → `add_signals` [seeded mock; `live` raises `NotImplementedError`] → `add_propensity` → `score` via `scoring.priority.score_accounts` + 2 golden tests → `route` → `dq_scoring` → `build_dashboard_data` / `load_output` / `load_dashboard`). Writes 7–8 sheet `priority_company_info_combined[_MOCK_SIGNALS].xlsx` and JSON to `ACCOUNT_PRIORITY_OUT`. *(Gotcha: Cell 84 sets `RUN_END_TO_END = True` despite docs saying `False`.)*
- **Lead Lists Pipeline (`python -m cloudstaff_dev.leads run <list>`):** 13 subprocess steps driven by [list.toml](../../Marketing%20Intelligence/lead_lists/apollo_emea/list.toml): `prepare` → `filings` → `news` → `jobs` → `parents` → `nlp` (`entities,events`) → `export` → `cqc` → `contracts` → `ownership` → `officers` → `grade` → `build` (plus monthly `trends --download` and optional `people_news`). Subprocess isolation is intentional because `leads/config.py` (`L`) and `registers/officers.py` hold module-level mutable globals.
- **Archived Prep / Mock Scripts (`Marketing Intelligence/archive/`, read by nothing in production):**
  - [generate_mock_workbook.py](../../Marketing%20Intelligence/archive/reference%20materials/scripts/generate_mock_workbook.py) — builds 400-account formula-driven `Priority_Score_Mock_Dataset.xlsx`.
  - [make_mock_data.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/make_mock_data.py) — generates 400 extra fictional accounts (`accounts_extra.csv`), `account_roles.csv`, and `seat_growth.csv`.
  - [prep.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/prep.py) — merges mock CSVs, checks workbook parity, applies `score_adjustments.json`, writes `account_priority_dashboard.json`.
  - [verify.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/verify.py) — headless Chrome/Edge DOM-vs-pandas parity verifier across 9 filter states.

### 2.4 Client Growth Project (`client_growth_project/`)

Authoritative docs: [client_growth_project/README.md](../../client_growth_project/README.md), [client_growth_dashboard/README.md](../../client_growth_project/work/client_growth_dashboard/README.md), [early_signal_prediction/plan.md](../../client_growth_project/work/early_signal_prediction/plan.md), [icp_growth_potential/plan.md](../../client_growth_project/work/icp_growth_potential/plan.md).

- **Shared Prep Library — [icp_prep.py](../../client_growth_project/work/icp_growth_potential/icp_prep.py):** Loads 13 tabs of `2026 New Monthly Billed Report.xlsx`, matches roles (`|kick - ed| <= 60d`), maps 10 regex role families (`role_function()`), computes vectorized event-sweep `peak_and_date5()`, resolves OPTI regions (`opti_region()`). Imported by both `prep.py` and `esp_data.py`.
- **Dashboard Prep — [prep.py](../../client_growth_project/work/client_growth_dashboard/prep.py):** Joins SC Engagement List + MyStaff (2) + `Region Reference` + `icp_prep` roles; writes `client_profile.csv`, 100%-reconciled `client_monthly.csv`, 5 `qa_*.csv` tables, and `client_monthly.json`.
- **Early Signal Features & Models — [esp_data.py](../../client_growth_project/work/early_signal_prediction/esp_data.py), [esp_models.py](../../client_growth_project/work/early_signal_prediction/esp_models.py), [make_notebook.py](../../client_growth_project/work/early_signal_prediction/make_notebook.py):** Anchors scope to `client_profile.csv`; builds 13 numeric + 3 categorical strictly day-0–90 features and targets A/B/C; generates 37-cell [early_signal_prediction.ipynb](../../client_growth_project/notebooks/early_signal_prediction.ipynb).
- **Excel Automation Skill (`client_growth_project/.claude/skills/cs-data-analytics/scripts/`):**
  - [cs_xl.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/cs_xl.py) — `CSWorkbook` formula-driven workbook engine (`DefinedName` `raw_*` ranges, `{r}/{first}/{last}/{c:Header}` templates, live `TEXT(...)` narratives via `num()`/`const()`, automatic 2-pass recalc & 8-gate QA). Consumed by [build_early_signal_prediction.py](../../client_growth_project/work/early_signal_prediction/build_early_signal_prediction.py) and [build_icp_growth_potential.py](../../client_growth_project/work/icp_growth_potential/build_icp_growth_potential.py).
  - [recalc.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/recalc.py) — headless recalculator trying LibreOffice (`soffice`) → Windows Excel COM (`pywin32`) → `xlwings`.
  - [profile_data.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/profile_data.py) (`load_source()` with SHA-256 & control totals), [stats_helpers.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py), [check_env.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/check_env.py), and share packager [make_share_package.py](../../client_growth_project/work/share_package/make_share_package.py).

### 2.5 Churn Analysis (`Churn Analysis/`)

Authoritative docs: [churn_analysis_readout.md](../../Churn%20Analysis/churn_analysis_readout.md), [churn_warning_signs_guide.md](../../Churn%20Analysis/churn_warning_signs_guide.md), [churn_outlook/README.md](../../Churn%20Analysis/work/churn_outlook/README.md), [churn_warning_signs/README.md](../../Churn%20Analysis/work/churn_warning_signs/README.md).

- **[churn_analysis_raw.ipynb](../../Churn%20Analysis/churn_analysis_raw.ipynb) (102 cells):** Part 1 loads 6 operational sources; joins `PB-4108.xlsx` via a **5-step cascade** (`shortcode+eng_id+user` → `eng_id+shortcode` → `eng_id+user` → `shortcode+user` closest date → `CSID` regex closest date) deduplicated to latest submitted; matches NCNS/Tardiness/Absences (`attendance_events()`) within active stints; melts wide `Late Payments.xlsx` year tabs; builds daily `events` & assertion-verified 28-column `timeline`. Part 2 builds monthly snapshots, 3-model fractional seat-churn scoring, salted-hash `C-XXXXXX` anonymisation, and JSON feeds for both dashboards.
- **[client_growth_5plus.ipynb](../../Churn%20Analysis/client_growth_5plus.ipynb)** & **[stable_seat_churn.ipynb](../../Churn%20Analysis/stable_seat_churn.ipynb):** Monthly month-end panel ETL, 1–2 seat growth & 3-month stable-seat churn analyses, Staff Report role joins via legacy `reference_code/JP_titles_cat_cleaning` `sys.path` lookup.
- **[Churn Analysis/reference code/](../../Churn%20Analysis/reference%20code/02_churn_eda.html):** Contains `02_churn_eda.html` plus byte-for-byte duplicates of `Disengagement/SC_disengagement.ipynb` and `SC_engagement_EDA.ipynb`.

### 2.6 Disengagement (`Disengagement/`)

Docs: [business_rules.md](../../Disengagement/business_rules.md), [data_dictionary.md](../../Disengagement/data_dictionary.md).
- **[SC_engagement_EDA.ipynb](../../Disengagement/SC_engagement_EDA.ipynb):** Profiles `SC Engagement List` and builds cleaned `sc_clean` (9 DQ flags, internal regex filter, `bench`/`end<start` exclusions).
- **[SC_disengagement.ipynb](../../Disengagement/SC_disengagement.ipynb):** Normalizes IDs/dates (`clean_id`, `clean_date`), runs 1:1 5-key join to `Seats Churn (OPERATIONAL)`, constructs event-sourced `+1`/`-1` headcount timeline, 30-day grace-period churn/backfill spells, 30-day held milestones, KM survival curves, and multi-age snapshot scoring. *(Caution: Cell 15 is a stale duplicate of Cell 4 that overwrites outputs if Run All is executed; raw load skips `sc_clean` filters.)*

### 2.7 Client Extraction (`Client Extraction (CS Jobs)/`)

Authoritative doc: [Client Extraction (CS Jobs)/CLAUDE.md](../../Client%20Extraction%20%28CS%20Jobs%29/CLAUDE.md).
- **[competitor_client_extraction.ipynb](../../Client%20Extraction%20%28CS%20Jobs%29/competitor_client_extraction.ipynb):** 10-step subtract-the-competitor regex + canonicalisation + persistent `client_terms_review.xlsx` pipeline operating over distinct `Company` strings (`write_book()` writes yellow reviewer tabs with dropdowns and pre-overwrite backups to `DATA_DIR/backups/`).
- **[export_client_map.py](../../Client%20Extraction%20%28CS%20Jobs%29/export_client_map.py):** Exports PII-free `competitor_clients.csv` (`COMPETITOR_MAP`) combining `Client Summary` and filtered `Work History Campaign`. *(Known bug: lines 25–26 import `company_keys` from removed repo-root `shared/` instead of `cloudstaff_dev.common.company_keys`.)*
- **[qwen_client.py](../../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py) & [review_suggestions.py](../../Client%20Extraction%20%28CS%20Jobs%29/review_suggestions.py):** Stdlib-only Ollama `/api/chat` client (`qwen3.5:4b`, JSON Schema, retries, `qwen_cache.jsonl`) appending 4 `LLM *` suggestion columns to `Needs Review`.

### 2.8 Lickimat (`Lickimat/`) *(Client-Specific POC)*

Authoritative docs: [Lickimat/README.md](../../Lickimat/README.md), [HANDOFF.md](../../Lickimat/HANDOFF.md), [CHANGE_warehouse_stock.md](../../Lickimat/CHANGE_warehouse_stock.md).
- **[rules.py](../../Lickimat/rules.py):** Rules-as-data module holding replenishment settings, `weekly_demand()`, `assess()`, and plain-English Rules-page tables.
- **[prep.py](../../Lickimat/prep.py):** 7-step ETL harmonising UK/US/AU Amazon FBA sheets, extracting `LM*` base codes, joining economics (exact SKU → unique ASIN), repairing swapped dates in VA `RECO` tabs, scoring 8 flags + GBP profit/week, and writing `lickimat_replenishment.json`.
- **[export_handoff.py](../../Lickimat/export_handoff.py):** Flattens JSON into 12 UTF-8-BOM handoff CSVs under `Dashboards/handoff_data/`.
- **[mock_warehouse.py](../../Lickimat/mock_warehouse.py):** Implements corrections C1–C4 + variant-aware `item_of()` + greedy warehouse allocation (`free_stock = max(0, on_hand - other_demand)`), generating `warehouse_stock.csv`, `other_demand.csv`, `expected_results.csv`, and `test_cases.csv` (planted scenarios S0–S9).

### 2.9 Adhoc (`Adhoc/Top roles APAC/`)

- **[top_roles_APAC.ipynb](../../Adhoc/Top%20roles%20APAC/top_roles_APAC.ipynb):** Contract-validated MyStaff + Staff Central + Staff Report join over last-12m APAC verticals (`AUFS`, `AUHE`, `AURE`, `AUBC`, `APAC`, `AURW`, `AUMS`), ranking top JP Titles/Categories. *(Still defines inline pre-migration `strip_title()`/`backfill_jp()`.)*
- **[code_arch.ipynb](../../Adhoc/Top%20roles%20APAC/code_arch.ipynb):** Reference architecture copy of Account Priority pipeline v0.4 (kept as template; do not confuse with live MI notebook).

### 2.10 UB Reason Categorizing (`reference_code/UB Reason categorizing/`)

- **[ub_reason_categorization.ipynb](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb) (12 phases, 60 cells):** Resilient Excel loader (copies on `PermissionError`), conservative `BLANK` detection, cached `all-MiniLM-L6-v2` embeddings (`.npz`), BERTopic (`UMAP` + `HDBSCAN`) + MMR cluster cards + agglomerative cosine outlier mini-themes, 2-stage file-exchange LLM taxonomy discovery/consolidation + Excel human review gate, character-budgeted per-note classification (`cache.jsonl`), Step 7b deterministic form-tree fallback, 10-sheet Excel workbook, Windows Excel COM values-only injection (`... - categorized.xlsx`, Phase 10), and form backfill workbook (Phase 11).

---

## 3. Entity Matching, Scraping, Caching & Overrides

### 3.1 Entity Matching & Identity Resolution

| Mechanism | Module | How It Works |
|---|---|---|
| **Company Keys & Rename Split** | [common/company_keys.py](../../src/cloudstaff_dev/common/company_keys.py) | `root_domain()` is always preferred over `name_key()` when domains exist. Never match 1-word `name_key()` standalone without domain/location corroboration. `ch_number()` zero-pads UK register numbers to 8 chars. `split_renamed()` splits `"Old Now New"` only when domain/email/LinkedIn/other-account evidence corroborates. |
| **News Identity Judge** | [signals/identity.py](../../src/cloudstaff_dev/signals/identity.py) | 5-step short-circuit order: (0) own `newsroom` always counts; (1) `name_rule` (English/named check, `auto_ambiguous` requiring company usage + `>=2` evidence pts, distinctive casing/passing-mention checks, small-company 1-word evidence + volume flip at `>=15` matches & `<20%` confirmed); (2) small-company spaCy `entity_check`; (3) `passing_phrase` veto (`<3` mentions); (4) `match_score >= 0.6`; (5) optional trained logistic combiner (`about_company.pkl`: `>=0.7` accept / `<=0.3` reject). |
| **Competitor CV Matching** | [leads/events.py](../../src/cloudstaff_dev/leads/events.py) | Matches leads against `COMPETITOR_MAP` via exact `name_key` (1-word `len>=6` + non-conflicting country), website stem (`len>=6`), or `difflib` `>=0.95` on 2+ word `>=10`-char names (`pending`, 0 pts). Confirmed matches set `prior_bpo_flag = "Yes"`. |
| **Owner/Director Matching** | [leads/enrich.py](../../src/cloudstaff_dev/leads/enrich.py), [leads/people_news.py](../../src/cloudstaff_dev/leads/people_news.py) | `person_key` (first+last word, honorifics dropped) links Companies House PSC owners & REST API officers to Apollo contacts, ranking `owner > co-owner > minority owner` (officers first) before Apollo seniority. Unmatched private owners export to `owners_to_find_<date>.csv`. |
| **JP Title & Role Matching** | [common/jp_titles.py](../../src/cloudstaff_dev/common/jp_titles.py), [common/roles.py](../../src/cloudstaff_dev/common/roles.py) | `backfill_jp()` blocks ambiguous or low-support keys rather than guessing. `RoleMatcher` screens `ONSITE` regex first, then embeds posted job titles with `all-MiniLM-L6-v2` against Staff Central JP titles (`>=0.80` counted in hiring points). |

### 3.2 Polite Scraping, HTTP & Browser Automation

- **HTTP client ([signals/http.py](../../src/cloudstaff_dev/signals/http.py)):** Per-host token-bucket `RateLimiter` (`1.0s` websites/ATS, `1.2s` Google/Bing, `1.5s` Gazette, `2.0s` CH API, `2.5s` Adzuna, `4.0s` Find a Tender), serial lock (`6.0s`) for GDELT, `Retry-After` compliance, exponential backoff, permanent-error short-circuiting.
- **Article extraction ([signals/reader/](../../src/cloudstaff_dev/signals/reader/reader.py)):** Decodes Google News redirect URLs (`google_news.py`), checks `robots.txt` (`fetch.py`), extracts text via JSON-LD `articleBody` → paragraph density → meta description (`extract.py`), plus structured `location()` metadata.
- **Careers scraping ([signals/jobs/careers.py](../../src/cloudstaff_dev/signals/jobs/careers.py)):** Auto-discovers careers pages, queries 16 public ATS APIs/HTML feeds + schema.org `JobPosting`, falls back to Playwright headless Chromium (`--no-browser` to disable), and detects hiring spikes over 21–120d snapshot history.

### 3.3 Caching Layers & Excel-Lock Safety

| Cache / State Layer | Location | Invalidation / Retention |
|---|---|---|
| Scraper SQLite (`news.db`) | `LOCAL/work/{signals,lead_lists/<list>}/news.db` | WAL mode; `source_coverage` incremental 2-day overlap; 30-day `company_profiles` TTL; 7-day `article_texts` transient-failure retry. |
| Bulk Public Registers | `LOCAL/cache/registers/` | Monthly ASIC/CH/CQC/FtS refreshes; daily PSC (`graph-<date>.pkl` + JSON caches) & Charity Commission; quarterly CH stats. |
| Companies House Officers | `<work>/officers_cache.json` | 30-day TTL (`--max-age 30`). |
| Pipeline Excel Pickles | `<DATA_DIR>/_pipeline_cache/*.pkl` | Invalidated by `(path, st_mtime, st_size, sheet, cols)` in Client Propensity & ICP. |
| NLP & LLM Content Caches | `LOCAL/cache/models/`, `qwen_cache.jsonl`, `artifacts/llm/classification/cache.jsonl`, `artifacts/embeddings/*.npz` | Keyed by SHA-1 / SHA-256 of normalized text + prompt/taxonomy/model version; reruns process only misses. |
| Excel-Locked Output Guard | `signals/news/{pipeline,check_sheet,testset}.py`, `ub_reason_categorization.ipynb` | On `PermissionError` (file open in Excel), writes a timestamped fallback copy or reads a temp copy (`_input_copy.xlsx`). |

### 3.4 Manual Override & Review Loop Stack

1. **`overrides.csv`** (`leads/prepare.py`) — pre-scrape aliases, context words, and ambiguity overrides.
2. **`article_check.xlsx`** (`signals/news/check_sheet.py`) — preserves reviewer verdicts across re-exports (parking removed rows in `"Marks without a row"`).
3. **`event_overrides.csv`** (`leads/collected.py` & `events.py`) — reclassifies or drops an entire 30-day event group at `reviewed` (`1.0`) confidence.
4. **`manual_events.csv`** (`leads/collected.py`) — injects missed events at full strength (`1.0`).
5. **`register_match_reviews.csv`** (`leads/enrich.py`) — confirms or rejects name-only CQC / Find a Tender matches.

---

## 4. Dashboard & Report Builders

### 4.1 Single-File Offline HTML Dashboard Builders

All Cloudstaff HTML dashboards share a 3-marker single-file build contract: `/*__TOKENS__*/` (Design System CSS), `<!--__LOGO__-->` (full-colour landscape SVG on white sidebar), and `/*__DATA__*/` (`json.dumps(..., allow_nan=False).replace("</", "<\\/")` for strict JSON and `<script>` safety).

| Builder | Template(s) & Pages | Validation & Output |
|---|---|---|
| **[src/cloudstaff_dev/dashboards/build.py](../../src/cloudstaff_dev/dashboards/build.py)** | [account_priority.html](../../src/cloudstaff_dev/dashboards/templates/account_priority.html) (`priorities`, `glossary`, `method`, `qa`); [lead_grades.html](../../src/cloudstaff_dev/dashboards/templates/lead_grades.html) (`leads`, `overview`, `gathered`, `fit`, `trends`, `method`, `qa`) | Runs strict schema validators (`validate_account_priority`, `validate_lead_grades`), auto-merges `industry_trends.json` into `lead_grades`, appends `_MOCK_SIGNALS` when mock, invokes `check_page.py` on `--check`. Writes to `MI_DASHBOARDS/`. |
| **[.claude/skills/cs-dashboard/](../../.claude/skills/cs-dashboard/SKILL.md)** | [scripts/build_dashboard.py](../../.claude/skills/cs-dashboard/scripts/build_dashboard.py), [scripts/check_page.py](../../.claude/skills/cs-dashboard/scripts/check_page.py), [assets/template.html](../../.claude/skills/cs-dashboard/assets/template.html), [assets/tokens.css](../../.claude/skills/cs-dashboard/assets/tokens.css), [cloudstaff-logo-landscape.svg](../../.claude/skills/cs-dashboard/assets/cloudstaff-logo-landscape.svg) | Canonical reusable skill builder & headless Chrome/Edge JS error checker used by `dashboards/build.py`, `ICP`, `Churn Analysis`, and `Lickimat`. |
| **[ICP/dashboard/](../../ICP/dashboard/README.md)** | [dashboard_template.html](../../ICP/dashboard/dashboard_template.html) (9 pages, live JS recalculation + Wilson CIs + chi-square) | Built via `.claude/skills/cs-dashboard/scripts/build_dashboard.py` → `ICP_OUT/html/<date>_ICP_Analytics_Dashboard.html`. |
| **[Churn Analysis/work/build_dashboards.py](../../Churn%20Analysis/work/build_dashboards.py)** | [churn_warning_signs/dashboard_template.html](../../Churn%20Analysis/work/churn_warning_signs/dashboard_template.html) (3 pages); [churn_outlook/dashboard_template.html](../../Churn%20Analysis/work/churn_outlook/dashboard_template.html) (5 pages) | Orchestrates `verify_onepager.py` / `verify_outlook.py` → `cs-dashboard` `build_dashboard.py` → `check_page.py` → [add_shortcodes.py](../../Churn%20Analysis/work/churn_outlook/add_shortcodes.py) (creates separate local-only `..._with_shortcodes.html`). |
| **[Lickimat/work/dashboard_template.html](../../Lickimat/work/dashboard_template.html)** | Offline replenishment dashboard with live Rules page driven by `rules.py` | Built via `cs-dashboard/scripts/build_dashboard.py` → `Dashboards/<date>_Lickimat_Replenishment_Dashboard.html`. |
| **[client_growth_project/work/client_growth_dashboard/](../../client_growth_project/work/client_growth_dashboard/build_dashboard.py)** | [dashboard_template.html](../../client_growth_project/work/client_growth_dashboard/dashboard_template.html) (12 tabs + pure-JS stats engine); [page_guide.html](../../client_growth_project/work/client_growth_dashboard/page_guide.html) | Local [build_dashboard.py](../../client_growth_project/work/client_growth_dashboard/build_dashboard.py) uses nested `.claude/skills/cloudstaff-design/`; [build_page_guide.py](../../client_growth_project/work/client_growth_dashboard/build_page_guide.py) prints a verified 1-page A4 PDF. *(Note: local Chrome helpers hardcode macOS paths.)* |

### 4.2 Excel Report Builders

- **Formula-driven QA-gated workbooks (`CSWorkbook`):** [cs_xl.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/cs_xl.py) + [recalc.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/recalc.py) (2-pass recalc, live narratives, 8 QA gates, `_DRAFT-QA-FAILED.xlsx` suffix on fail) used in `client_growth_project` (`Early Signals` 10 tabs, `High Growth Account Profile` 14 tabs).
- **Styled analytical workbooks (`openpyxl`):** `Client Propensity` ([step5_output.py](../../Client%20Propensity/mi_pipeline/step5_output.py), 14 tabs; [step5_extract.py](../../Client%20Propensity/mi_pipeline/step5_extract.py), 8 tabs), `ICP` ([step6_outputs.py](../../ICP/icp_pipeline/step6_outputs.py), 16 tabs with 3-color conditional formatting), `Lead Grading` ([leads/export.py](../../src/cloudstaff_dev/leads/export.py), 5 tabs; [people_news.py](../../src/cloudstaff_dev/leads/people_news.py), 3 tabs), `News Scraper` ([check_sheet.py](../../src/cloudstaff_dev/signals/news/check_sheet.py), dropdowns + mark preservation), `Client Extraction` (`write_book()`, yellow inputs + backups), and `UB Reason` (10-sheet `xlsxwriter` + Phase 10 Windows Excel COM values-only injector).

---

## 5. Testing, QA & Verification Suites

### 5.1 Suite Inventory & Run Commands

| Suite / Location | Framework / Scope | Exact Run Command / Entry Point | What It Verifies |
|---|---|---|---|
| **Core Unit Tests (`tests/`)** | stdlib `unittest` (57 tests, ~0.6s, offline, zero DB/network deps) | `.venv\Scripts\python.exe -m unittest discover -s tests -t . -v` | [test_config.py](../../tests/leads/test_config.py) (4), [test_identity.py](../../tests/signals/test_identity.py) (28), [test_adzuna.py](../../tests/signals/test_adzuna.py) (10), [test_check_sheet.py](../../tests/signals/test_check_sheet.py) (4), [test_officers.py](../../tests/signals/test_officers.py) (3), [test_icp_pipeline.py](../../tests/test_icp_pipeline.py) (8: 30d/60d holds, right-censoring, alignment guard, `<15` pos gate, Gower lookalikes, `_json_safe`, audit regressions). |
| **News Scraper Evals (`News Scraper/eval/`)** | Offline Python harnesses + Claude gold sets & synthetic headlines | `.venv\Scripts\python.exe "News Scraper/eval/eval_events.py"`<br>`.venv\Scripts\python.exe "News Scraper/eval/eval_identity.py" --show errors` | [eval_events.py](../../News%20Scraper/eval/eval_events.py) (build/holdout precision & recall on [gold_events.csv](../../News%20Scraper/eval/gold_events.csv)); [eval_identity.py](../../News%20Scraper/eval/eval_identity.py) (`TARGET_PRECISION=0.90` on [gold_identity.csv](../../News%20Scraper/eval/gold_identity.csv)); blind headline testset (`signals testset`); 1,210-row [synthetic_headlines.xlsx](../../News%20Scraper/eval/synthetic_headlines.xlsx). |
| **Account Priority Golden & DQ Suites** | In-notebook assertions + read-only fixtures | Cells 48, 57, 63, 64, 75, 78 of [format_priority_data.ipynb](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb) | 4 DQ gate suites (merge, propensity, scoring, dashboard) + 0-mismatch Golden Test 1 ([fixtures/accounts.csv](../../Marketing%20Intelligence/account_priority/fixtures/accounts.csv), 15 cols) and Golden Test 2 ([fixtures/account_priority_dashboard.json](../../Marketing%20Intelligence/account_priority/fixtures/account_priority_dashboard.json), 10 cols). |
| **Headless Dashboard Smoke Check** | Headless Chrome / Edge DOM error catcher | `.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\check_page.py <dashboard.html>` | Injects `window.onerror`/`unhandledrejection`/`console.error` catcher across every `data-page="..."` tab; asserts `errors: []`. Invoked automatically by `dashboards.build --check` and `Churn Analysis/work/build_dashboards.py`. |
| **`client_growth_project/` Excel 8-Gate QA** | Automated G1–G8 gate engine + multi-round review reports | Automatic in `CSWorkbook.save()`, or [qa_check.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/qa_check.py) + [reconcile.py](../../client_growth_project/work/early_signal_prediction/reconcile.py) | [qa.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/qa.py) checks G1 SHA-256 & cell-by-cell raw parity, G2 missingness/decisions, G3 zero Excel formula errors, G4 pandas recomputation, G5 live reconciliation, G6 sample sizes, G7 narrative hygiene, G8 6 analyst attestations. Audit trail in [client_growth_project/qa/](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_RECONCILE.md). |
| **`client_growth_project/` HTML/JS QA** | Headless Chrome DOM + `scipy.stats` parity | [check_page.py](../../client_growth_project/work/client_growth_dashboard/check_page.py), [verify_stats.py](../../client_growth_project/work/client_growth_dashboard/verify_stats.py), [phase4_checks.py](../../client_growth_project/work/client_growth_dashboard/phase4_checks.py), [qa_full.py](../../client_growth_project/work/client_growth_dashboard/qa_full.py) | Re-derives every CSV/JSON/Chart.js dataset/table from raw Excel, traces 5 clients end-to-end, and verifies pure-JS Kruskal-Wallis & chi-square against `scipy.stats` to `< 1e-6` (`max diff = 1.3e-12`). *(Requires cross-platform Chrome path fix on Windows.)* |
| **Churn Analysis Pre-Build Verifiers** | Pre-build JSON mathematical & privacy validators | [verify_onepager.py](../../Churn%20Analysis/work/churn_warning_signs/verify_onepager.py), [verify_outlook.py](../../Churn%20Analysis/work/churn_outlook/verify_outlook.py) | Asserts full indicator→feature→timeline traceability, exit sums, monotone capacity/gains curves, SHAP additivity (`< 5e-4`), `C-[0-9A-F]{6}` anonymisation, and zero leaked `"Shortcode":` keys. |
| **Lickimat Verification & Scenarios** | Independent raw-to-JSON reconciliation + synthetic assertions | `.venv\Scripts\python.exe Lickimat/verify.py`<br>`.venv\Scripts\python.exe Lickimat/mock_warehouse.py` | [verify.py](../../Lickimat/verify.py) re-reads raw Excel independently of `prep.py`/`rules.py` to assert row/unit conservation, formula recomputation, R1 (`cover < 4 => reco > 0`), and GBP profit math. [mock_warehouse.py](../../Lickimat/mock_warehouse.py) validates scenarios S0–S9 and warehouse allocation bounds. |
| **Client Extraction & UB Reason QA** | Unbiased holdout & strict JSON schema checks | Step 10 of [competitor_client_extraction.ipynb](../../Client%20Extraction%20%28CS%20Jobs%29/competitor_client_extraction.ipynb); Phase 8 of [ub_reason_categorization.ipynb](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb) | Unbiased `accuracy_check.xlsx` (40 `client found` + 10 `no client`, never fed back into rules); UB Reason batch schema validator (`validate_response.py`, gitignored under `artifacts/`), stratified 500-row validation + blind spot-checks + Phase 10 cell-by-cell COM workbook verification. |

### 5.2 Known Verification Gotchas

- **`eval_events.py` vs new event categories:** [gold_events.csv](../../News%20Scraper/eval/gold_events.csv) has 0 rows for `Contract / partnership win` and `Product launch`, and `eval_events.py` does not remap them to `Other` — predictions in those two classes count as false positives today.
- **`eval_identity.py` lookback decay:** `judge_all()` applies the 180-day lookback relative to today's date, so evaluation coverage decays on static databases.
- **Duplicate `data-page="qa"` attribute:** `check_page.py` checks the `qa` view twice on [account_priority.html](../../src/cloudstaff_dev/dashboards/templates/account_priority.html) because both a nav link and an inline link carry `data-page="qa"`.
- **macOS-only Chrome helpers in `client_growth_project/`:** `build_page_guide.py`, `check_page.py`, `verify_stats.py`, and `qa_full.py` hardcode `/Applications/Google Chrome.app/...` and Unix `pkill`; prefer repo-root [.claude/skills/cs-dashboard/scripts/check_page.py](../../.claude/skills/cs-dashboard/scripts/check_page.py) on Windows.
