# Cloudstaff Dev — Data Sources & Lineage Catalog

> **Audience:** Engineers, analysts, and coding agents working in `cloudstaff_dev`.
> **Scope:** Storage topology, internal exports, external APIs/scrapers/public registers, SQLite schemas, reference lookup tables, manual overrides, and cross-project data lineage.
> **Companion Doc:** See [data_engineering.md](data_engineering.md) for package architecture, ETL pipelines, entity matching, dashboard builders, and QA suites.

## Contents

- [1. Storage Topology & Environment Configuration](#1-storage-topology--environment-configuration)
- [2. Internal Data Sources](#2-internal-data-sources)
- [3. External APIs, Scrapers, Public Registers & Local LLM Endpoints](#3-external-apis-scrapers-public-registers--local-llm-endpoints)
- [4. Reference Lookup Tables & Manual Overrides](#4-reference-lookup-tables--manual-overrides)
- [5. Cross-Project Data Lineage](#5-cross-project-data-lineage)

---

## 1. Storage Topology & Environment Configuration

All confidential client/staff exports, SQLite databases, bulk public registers (~3.6 GB), trained models, and built HTML dashboards live **outside git** (enforced by [.gitignore](../../.gitignore)). The canonical path registry is [src/cloudstaff_dev/common/paths.py](../../src/cloudstaff_dev/common/paths.py).

### 1.1 External Roots & `paths.py` Constants

| Constant | Default Resolution | Env Override | Purpose |
|---|---|---|---|
| `REPO` | Repo root (`Path(__file__).resolve().parents[3]`) | — | Code, docs, reference lookup tables, and fixtures only. |
| `PROJECTS` | `~/OneDrive - Cloudstaff Pty Ltd/Desktop/Projects` (fallback `~/Desktop/Projects`) | `CS_PROJECTS_DIR` | OneDrive-synced shared inputs, cross-project handoffs, and built HTML dashboards. |
| `LOCAL` | `~/cloudstaff_data` | `CS_LOCAL_DIR` | Unsynced high-churn/large files: SQLite DBs, bulk register downloads, ML caches. |
| `SHARED_DATA` | `PROJECTS / "Data"` | — | Shared internal exports (MyStaff, Staff Central, HubSpot). |
| `STAFF_REPORT_GLOB` | `"**/Staff Report with Details*.xlsx"` | — | Glob under `SHARED_DATA` resolved by `paths.staff_report()` (sorted by `st_mtime`). |
| `CACHE` | `LOCAL / "cache"` | — | Local cache root. |
| `REGISTERS` | `CACHE / "registers"` | — | Re-downloadable public registers: AU ASIC, UK Companies House, `psc/`, `cqc/`, `fts/`, `charity/`, `ch_snapshots/`, `ch_stats/`. |
| `MODELS` | `CACHE / "models"` | — | Cached NLP artifacts (`about_company.pkl`, `setfit_category/`, `setfit_checkpoints/`, `event_clf_<hash>.pkl`). |
| `WORK` | `LOCAL / "work"` | — | Working SQLite databases and API caches. |
| `SIGNALS_WORK` | `WORK / "signals"` | — | General company/segment scraper DB (`news.db`) and scratch `out/`. |
| `COMPETITOR_MAP` | `PROJECTS / "Competitor Analysis (client scrape)" / "data" / "competitor_clients.csv"` | — | Competitor-to-client map exported by `Client Extraction (CS Jobs)`. |
| `MI` | `PROJECTS / "Marketing Intelligence Priority"` | — | Marketing Intelligence root (`MI_INPUTS`, `MI_OUTPUTS`, `MI_DASHBOARDS`, `MI_ARCHIVE`). |
| `APOLLO_INPUTS` / `HUBSPOT_INPUTS` / `MYSTAFF_INPUTS` / `PROPENSITY_INPUTS` | `MI_INPUTS / {apollo, hubspot, mystaff, propensity}` | — | MI raw inputs and Client Propensity extract drop folder. |
| `ACCOUNT_PRIORITY_OUT` | `MI_OUTPUTS / "account_priority"` | — | `priority_company_info_combined*.xlsx` and `account_priority_dashboard_data*.json`. |
| `SEGMENTS_OUT` | `MI_OUTPUTS / "segments"` | — | Segment scraper outputs (`industry_trend.csv`, `segment_*.csv`, `publishers.csv`). |
| `INDUSTRY_TRENDS_OUT` | `MI_OUTPUTS / "industry_trends"` | — | UK Companies House + PSC market trends (`industry_trends.json`). |
| `CLIENT_PROPENSITY_DATA` | `PROJECTS / "Client Propensity" / "Data"` | — (`MIA_DATA_DIR` in `Client Propensity/config.py`) | Client Propensity raw exports, `_pipeline_cache/`, and default output folder. |
| `YOGA_INPUTS` | `CLIENT_PROPENSITY_DATA / "Yoga"` | — | AMER/APAC growth-opportunity research CSVs (`*-growth-opportunity-*.csv`). |
| `CLIENT_SIZE_OUT` | `CLIENT_PROPENSITY_DATA / "client_size"` | — (`MIA_CLIENT_SIZE_DIR` in `Client Propensity/config.py`) | Parsed client size CSVs (`client_size_*.csv`) and enriched client workbooks. |
| `ICP_DATA` / `ICP_OUT` | `PROJECTS / "ICP" / {Data, Outputs}` | — (`ICP_DATA_DIR`, `ICP_OUTPUT_DIR` in `ICP/config.py`) | ICP Analytics inputs, `_pipeline_cache/`, 16-sheet workbook, JSON, and HTML dashboards. |

**Per-lead-list layout via `paths.lead_list(name)`** ([paths.py](../../src/cloudstaff_dev/common/paths.py#L77-L82)):
- `inputs`: `APOLLO_INPUTS / name.removeprefix("apollo_")` (overridable via `inputs` in `list.toml`, resolved under `MI_INPUTS`).
- `work`: `WORK / "lead_lists" / name` — isolated `news.db`, trial-only `adzuna.db`, `companies.csv`, `parents.csv`, `officers_cache.json`, `web_company_numbers.json`, `cqc_snapshots/`.
- `collected`: `MI_OUTPUTS / "collected" / name` — `company_summary.csv`, `signal_events.csv`, `review.csv`, `article_check.xlsx`, `cqc_*.csv`, `contract_awards.csv`, `ownership.csv`, `officers.csv`, trial `adzuna_coverage.*`.
- `grades`: `MI_OUTPUTS / "lead_grades" / name` — `lead_grades_<name>.xlsx`, `lead_grades_<name>.json`, `owners_to_find_<date>.csv`, `people_in_news_<name>_<date>.xlsx`.

**Projects not yet wired to `paths.py`:**
- `client_growth_project/` — reads repo-local gitignored folders (`data/raw/`, `data/Organic rate/`, `outputs/`).
- `Churn Analysis/` — uses `Path.home() / "Desktop/Projects/Churn Analysis"` and `Desktop/Projects/Data/Top_roles_APAC_adhoc` (plus hardcoded Windows path in legacy `reference code/SC_*.ipynb`).
- `Disengagement/` — hardcoded `<USERPROFILE>\Desktop\Projects\Disengagement\Data\`.
- `Client Extraction (CS Jobs)/` — hardcoded `<USERPROFILE>\Desktop\Projects\Competitor Analysis (client scrape)\data\` (writes `COMPETITOR_MAP`).
- `Lickimat/` — defaults to `~/Desktop/Projects/Client/Lickimat/` (overridable via `--src` / `--out`).
- `Adhoc/` — `Path.home() / "Desktop/Projects/Data/Top_roles_APAC_adhoc"` (`top_roles_APAC.ipynb`) and `Desktop/Projects/Marketing Intelligence Priority/Data` (`code_arch.ipynb`).
- `reference_code/UB Reason categorizing/` — reads `<USERPROFILE>\OneDrive - Cloudstaff Pty Ltd\Desktop\Projects\Churn Analysis\Data\PB4108 Disengagement 2020 onwards.xlsx`; writes local gitignored `artifacts/`, `taxonomy/`, `outputs/`.

### 1.2 Repo-Tracked Reference & Config Folders

- [references/mystaff_industry/](../../references/mystaff_industry/README.md) — canonical 18-group / 6-sector industry mapping and UK SIC 2007 crosswalk.
- [references/staffcentral_jp_category/](../../references/staffcentral_jp_category/README.md) — Staff Central JP Category merges, 3-step imputation lookup, and coverage stats (names/counts only; Designations with `< 5` staff excluded).
- [Marketing Intelligence/lead_lists/apollo_emea/](../../Marketing%20Intelligence/lead_lists/apollo_emea/list.toml) — `list.toml` plus hand-maintained override CSVs (`overrides.csv`, `event_overrides.csv`, `manual_events.csv`, `register_match_reviews.csv`).
- [src/cloudstaff_dev/signals/segments/segment_sources.csv](../../src/cloudstaff_dev/signals/segments/segment_sources.csv) — 81 curated trade press, regulator, and industry-body sources.

### 1.3 Environment Variables & `.env` Keys

API secrets are loaded from process environment variables first, falling back to a git-ignored repo-root `.env` via [src/cloudstaff_dev/common/env.py](../../src/cloudstaff_dev/common/env.py).

**API keys declared in [.env.example](../../.env.example) (names only — never commit values):**

| Env Var | Service | Consumer Module | Policy / Guardrail |
|---|---|---|---|
| `ADZUNA_APP_ID` | Adzuna UK Jobs API | [signals/jobs/adzuna.py](../../src/cloudstaff_dev/signals/jobs/adzuna.py) | **14-day evaluation trial only.** Commercial lead-gen requires a written licence; never feed into `news.db` or grading. |
| `ADZUNA_APP_KEY` | Adzuna UK Jobs API | [signals/jobs/adzuna.py](../../src/cloudstaff_dev/signals/jobs/adzuna.py) | Passed in query params; must be redacted via `scrub()` in all logs/errors. |
| `COMPANIES_HOUSE_API_KEY` | UK Companies House Live REST API | [signals/registers/officers.py](../../src/cloudstaff_dev/signals/registers/officers.py) | Free REST key (HTTP Basic username, blank password) for current company officers. |

**Non-secret path & runtime overrides:**
- Core roots ([paths.py](../../src/cloudstaff_dev/common/paths.py)): `CS_PROJECTS_DIR`, `CS_LOCAL_DIR`.
- Client Propensity ([Client Propensity/config.py](../../Client%20Propensity/config.py)): `MIA_DATA_DIR`, `MIA_OUTPUT_DIR`, `MIA_DASHBOARD_DIR`, `MIA_EXTRACT_COPY_DIR`, `MIA_CLIENT_SIZE_DIR`.
- ICP Analytics ([ICP/config.py](../../ICP/config.py)): `ICP_DATA_DIR`, `ICP_OUTPUT_DIR`, `ICP_INDUSTRY_FALLBACK_FILE`.
- NLP runtime ([signals/news/nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py)): `TOKENIZERS_PARALLELISM` (defaulted to `"false"`).

---

## 2. Internal Data Sources

### 2.1 Master Internal Source Inventory

| Source | File Pattern / Location | Sheet(s) | Key Columns & Join Keys | Refresh / Parsing Nuances | Readers / Writers |
|---|---|---|---|---|---|
| **MyStaff Client List** | `CONFIDENTIAL Mystaff*.xlsx` (`MYSTAFF_INPUTS`, `CLIENT_PROPENSITY_DATA`, `ICP_DATA`, `SHARED_DATA`), `mystaff 1005 v2.xlsx`, `mystaff client list.xlsx` | `MyStaff` (or `MyStaff (2)` + `Region Reference` in `mystaff 1005 v2.xlsx`) | **Keys:** `Shortcode`, `CRM Company ID` (= HubSpot `Record ID`). **Fields:** `Client`, `Active`, `Internal (Yes / No)`, `Website URL`, `Office Address State/Country`, `Region`, `Custom_Division (Hubspot)`, `Industry Hubspot`, `Industry Roll Up`, `Total Staff`, `Date of First Staff Engagement`, `Tenure`, `Month to Date`..`Month-5 Movement Add`. | **1)** Contains ~1.05M empty formatted trailing rows — always filter `dropna(subset=["Shortcode"])` immediately. **2)** **Column-alignment corruption bug:** exports `11092026` and `12142026` have row-shifted `Industry Hubspot`/`Industry Roll Up` (4–15% name match vs 82–100% on `10052026`); use ICP's alignment guard (`>= 0.60` fallback to `10052026`). **3)** Reflects current snapshot (using as historical ML feature leaks survival). | **Read:** Account Priority, Client Propensity, `client_size.py`, ICP, `client_growth_project`, Churn Analysis, Disengagement, Adhoc. **Write:** Manual export. |
| **Staff Central — Engagement List** | `SC Engagement List*.xlsx`, `Engagement List 12092026.xlsx` (`CLIENT_PROPENSITY_DATA`, `ICP_DATA`, `client_growth_project/data/`, `Disengagement`, `Churn Analysis`) | Sheet 0 (or `Engagement List 12092026`) | **Keys:** `Shortcode`, `CSID`, `Engagement ID`, `Username`. **Fields:** `Client Name`, `Engagement Status` (`engage`/`disengage`/`bench`), `Engagement Date`, `Disengagement Date`, `Category`, `Employment Status`, `User Status`; newer `12092026` embeds `JP Category (All)`, `JP Title (All)`, `Designation`, `Department`, `Top Division`, `Vertiocal (based on Mystaff)` *(sic)*. | `Category` (Engaged/RTG/Hub), `Employment Status`, and `User Status` are **current person-level** fields, NOT point-in-time (caused Round-1 target leakage in Early Signal Prediction). Strip `.0` float artifacts from `Engagement ID`/`CSID` before joining. | **Read:** Client Propensity, ICP, `client_growth_project`, Churn Analysis, Disengagement, Adhoc. **Write:** Manual export. |
| **Staff Central — Staff Report with Details** | `SHARED_DATA / "**/Staff Report with Details*.xlsx"` (resolved by `paths.staff_report()`) | Sheet 0 | **Keys:** `CSID`, `Engagement ID`. **Fields:** `JP Title (All)`, `JP Category (All)`, `Designation (All)`. | **`paths.staff_report()` sorts by `st_mtime`, not filename** (because filenames embed `dd-Mon-yyyy`). Re-saving an older file will silently make it win! Contains 1 row per person (latest engagement), so exact `Engagement ID` match leaks retention unless conditioned. | **Read:** `common/roles.py` (Lead Grading), `Churn Analysis/{client_growth_5plus,stable_seat_churn}.ipynb`, `Adhoc/Top roles APAC`. **Write:** Manual export. |
| **Staff Central — Legacy Export** | `CLIENT_PROPENSITY_DATA / "StaffCentral 09142026.xlsx"` | Sheet 0 | **Keys:** `CSID`, `Engagement ID` (certainty check). **Fields:** `Department (All)`, `JP Category (All)`, `JP Title (All)`, `Designation (All)`, `Engagement Status (All)`, `Engagement Date`. | Used by `Client Propensity` to learn the 3-step JP Category imputation cascade and publish `references/staffcentral_jp_category/`. | **Read:** `Client Propensity`. **Write:** Manual export. |
| **Monthly Billed Report** | `client_growth_project/data/.../2026 New Monthly Billed Report.xlsx` | 13 tabs: `All Billed New Staff 2.0`, `2023/2024 Closed Seats`, `Gross 2025`, `January`–`September 2026` | **Join:** normalized staff name + `|Kick-off Date - Engagement Date| <= 60d` (preferring same `Client Shortcode`). **Fields:** `Role`. | Achieves 83.9% match rate (20% in 2020, 82–97% in 2021+); mapped into 10 role-function regex families in `icp_prep.py`. | **Read:** `client_growth_project` (`icp_prep.py`, `prep.py`, `esp_data.py`). **Write:** Manual export. |
| **HubSpot Company Report** | `HUBSPOT_INPUTS / "hubspot-core-report-*.xlsx"` (newest by filename) | Sheet 0 | **Keys:** `Record ID` (= MyStaff `CRM Company ID`), `Website URL` (domain match). **Fields:** `Company name`, `Number of Employees`, `Industry`, `Annual Revenue`, `Financial Reports`. | Read `Record ID` / `crm_company_id` as `dtype=str` to prevent float `.0` corruption. Region inferred via 5-step ccTLD/name/Financial Reports cascade when unmatched to MyStaff. | **Read:** Account Priority (`format_priority_data.ipynb`), `Adhoc/Top roles APAC/code_arch.ipynb`. **Write:** Manual export. |
| **Apollo Lead Exports** | `APOLLO_INPUTS / <region> / "apollo-contacts-export*.csv"` (e.g., `apollo/emea/`) | CSV (UTF-8) | **Keys:** `Apollo Account Id` (`AP-<id>`), `Website`, contact email domain. **Fields:** `Company Name`, `Company Name for Emails`, `Company City/Country`, `# Employees`, `Latest Funding`, `Parent company (Apollo data)`, `Industry`, `SIC Codes`, `NAICS Codes`, `Technologies`, `Annual Revenue`, `Company Linkedin Url`, contact name/title/seniority/email/status. | Contact-level CSVs are deduplicated to 1 row/company in `leads/prepare.py` (stripping all contact PII before scraping) and re-joined at grading time in `leads/apollo.py`. `Latest Funding` populated expands news lookback from 180d to 365d. | **Read:** `cloudstaff_dev.leads` (`prepare.py`, `apollo.py`, `people_news.py`). **Write:** Manual Apollo export. |
| **Yoga / Growth-Opportunity Research** | `YOGA_INPUTS / "*-growth-opportunity-*.csv"` (UTF-8-SIG); `ICP_DATA / "*-growth-opportunity-*.xlsx"` | CSV / Sheet 0 | **Key:** `Client shortcode` (uppercased). **Fields:** free-text `Revenue`, `Employees`, `Offices`, `Client name`; `.xlsx` adds `Strategic tier`, Conservative/Optimistic/Aggressive seats to add. | Researched subset only (survivorship bias if evaluated against full cohort). Must subtract Cloudstaff seats carefully — use ICP's `NaN` rule when `employees - peak_seats <= 0` (Client Propensity's `.clip(lower=1)` is a known bug). | **Read:** `Client Propensity/client_size.py`, `ICP/icp_pipeline/step1_load.py`. **Write:** Research team; `client_size.py` writes `CLIENT_SIZE_OUT / client_size_*.csv`. |
| **Competitor Client Map** | `paths.COMPETITOR_MAP` (`Competitor Analysis (client scrape)/data/competitor_clients.csv`) | CSV | **Keys:** `name_key`, `client_name`. **Fields:** `competitor`, `rows_confirmed`, `rows_pending`, `client_locations`, `source` (`extracted` \| `campaign field`), `status` (`confirmed` \| `pending`), `extracted_on`. | Derived from `candidate_tracker_report_extract.xlsx` (18k+ candidate resume employer rows) via `client_extraction_output.xlsx`. Exported CSV contains **company names only** (zero candidate PII). | **Write:** `Client Extraction (CS Jobs)/export_client_map.py`. **Read:** `cloudstaff_dev.leads.events` (`prior_bpo_flag`, 17 pts). |
| **UB Disengagement Tickets (PB-4108)** | `Churn Analysis/Data/PB-4108.xlsx` (`UB Staff Disengagement`); `PB4108 Disengagement 2020 onwards.xlsx` (`PB 4108`) | `UB Staff Disengagement` / `PB 4108` | **Keys:** `Ticket no.`, `Engagement ID`, `Client ShortCode`, `CS Username`. **Fields:** `Submitted at`, `Date Disengagement`, `Termination Notice Date`, `End of Billing Date`, `Reason for Disengagement:` (**with colon** = free-text note), `Reason for Disengagement` (**without colon** = direction dropdown), 15 `Type of *` form-tree columns, 4 rating fields. | **1)** Embedded `UB4108` tab in `Churn Analysis 10312026 - updated.xlsx` is silently truncated at 6,800 rows — always read full `PB-4108.xlsx`. **2)** Detailed sub-reasons are sparse pre-2023 (0% in 2021, ~25% in 2022). **3)** Strip `{{FIELD_...}}` template placeholders and convert Excel serial dates (`origin="1899-12-30"`). | **Read:** `Churn Analysis/churn_analysis_raw.ipynb`, `client_growth_5plus.ipynb`, `reference_code/UB Reason categorizing/`. **Write:** UB export; UB Reason Phase 10–11 writes `... - categorized.xlsx` & `... - backfill to 2024-03.xlsx`. |
| **Churn Master, Attendance, Payments & NPS** | `Churn Analysis/Data/`: `Churn Analysis 10312026 - updated.xlsx`, `NCNS.xlsx`, `Tardiness.xlsx`, `Absences.xlsx`, `Late Payments.xlsx`, `Client NPS.xlsx`, `Seats Churn (OPERATIONAL) CALC *.xlsx` | `Engagement Raw`, `'UB Retraction '` *(trailing space!)*, `NCNS`, `Tardiness`, `Absences`, `2023`–`2026`, `Engagement List (Raw)` | **Keys:** `Shortcode`, `CSID`/`Employee ID`, `Engagement ID`, `Log ID`, `Username`. | **1)** Tab `'UB Retraction '` has a trailing space. **2)** `Absences.xlsx` ends **16 Feb 2026** (later months must be `NaN`, not `0`). **3)** `NCNS` jumped ~10× in Jan 2026 & `Tardiness` jumped ~3× in Q3 2026 (normalize within `month × size_band`). **4)** `Late Payments.xlsx` is missing Dec 2024. | **Read:** `Churn Analysis/` notebooks, `Disengagement/SC_disengagement.ipynb`. **Write:** Operational exports. |
| **Lickimat Amazon FBA & 3PL Warehouse Exports** *(client-specific)* | `~/Desktop/Projects/Client/Lickimat/`: `INVENTORY_RECOMMENDATION2.xlsx`, `LICKIMAT TABLE .xlsx` *(trailing space before `.xlsx`!)*, `Warehouse change (mock)/data/{warehouse_stock,other_demand}.csv` | `{UK,US,AU} RAW DATA`, `{UK,US,AU} RECO` (`header=1`); `{UK,US,AU,DE} Report`; CSVs | **Keys:** `snapshot-date`, `sku`, `asin`, derived `LM*` base/variant `item` + `store` (`UK`/`US`/`AU`). **Fields:** `available`, `inbound-quantity`, `fc-transfer`, `Reserved FC Processing`, `units-shipped-*`, `your-price`, `net proceed total`, `on_hand`, `other_demand`. | UK/US vs AU raw sheets use different column headers (harmonised by `prep.py` `SCHEMA`). VA `RECO` sheets contain day/month-swapped dates (auto-repaired in `prep.py`). Wholesale/brick-and-mortar `other_demand.csv` is currently mock-generated (`mock_warehouse.py`) pending real 3PL files (`Trilanco` UK, `Extensiv` US, AU 3PL). | **Read:** `Lickimat/{prep,verify,mock_warehouse}.py`. **Write:** `Lickimat/prep.py` (`lickimat_replenishment.json`), `export_handoff.py` (12 CSVs), `mock_warehouse.py` (4 CSVs). |

### 2.2 Critical Internal Data Nuances (Agent Checklist)

1. **`staff_report()` uses `mtime`, not filename** ([paths.py](../../src/cloudstaff_dev/common/paths.py#L112-L116)): Never copy or re-save an older `Staff Report with Details*.xlsx` inside `PROJECTS/Data/`. The same `st_mtime` selection applies to `account_priority_dashboard_data*.json` in [dashboards/build.py](../../src/cloudstaff_dev/dashboards/build.py), CQC active CSVs in [ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py), and CH stats `.xlsx` in [industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py).
2. **MyStaff `11092026` / `12142026` industry misalignment** ([ICP/icp_pipeline/step1_load.py](../../ICP/icp_pipeline/step1_load.py)): Always validate name-vs-industry alignment (`>= 0.60` across Accounting/Real Estate/Legal keywords) before trusting newer MyStaff industry columns; fall back to `CONFIDENTIAL Mystaff 10052026.xlsx` if alignment fails.
3. **Literal `"None"` in scraper/scoring CSVs**: `"None"` means *"checked, nothing found"* (0.0 signal), distinct from `""` (*"unknown / never checked"*). Always read with `keep_default_na=False, na_values=[""]`.
4. **String IDs in CSVs**: Always pass `dtype={"shortcode": str, "crm_company_id": str}` when reading Propensity or Account Priority CSVs to prevent blank values from coercing HubSpot IDs to floats.
5. **Priority List sheet casing mismatch**: `Client Propensity/mi_pipeline/step1_format.py` reads `sheet_name="priority_list"` (lowercase, matching `format_priority_data.ipynb`), whereas `Client Propensity/client_size.py` reads `sheet_name="Priority List"` (Title Case).

---

## 3. External APIs, Scrapers, Public Registers & Local LLM Endpoints

### 3.1 External APIs, Feeds & Public Registers

| Source | Endpoint / Source URL | Auth / Env Var | Rate Limit & Caching | Reader / Collector Module |
|---|---|---|---|---|
| **Google News RSS** | `https://news.google.com/rss/search` | None | `1.2s`/req (`key="google"`); auto-splits windows monthly on 100-item cap; queries capped at 28 words (Google silently truncates >32 words). | [signals/news/sources.py](../../src/cloudstaff_dev/signals/news/sources.py), [signals/segments/segment.py](../../src/cloudstaff_dev/signals/segments/segment.py) |
| **Google News URL Decode** | `news.google.com/rss/articles/{gid}` + `.../DotsSplashUi/data/batchexecute` (`Fbv4je`) | None | `1.2s`/req; tries legacy base64 payload before unofficial `batchexecute` RPC (`decode_failed` handled gracefully). | [signals/reader/google_news.py](../../src/cloudstaff_dev/signals/reader/google_news.py) |
| **Bing News RSS** | `https://www.bing.com/news/search?format=rss` | None | `1.2s`/req (`key="bing"`); unwraps Bing redirect URLs. | [signals/news/sources.py](../../src/cloudstaff_dev/signals/news/sources.py) |
| **GDELT DOC 2.0** | `https://api.gdeltproject.org/api/v2/doc/doc` | None | Serial lock, `6.0s` cooldown after request finish, `<= 89d` rolling window. | [signals/news/sources.py](../../src/cloudstaff_dev/signals/news/sources.py) |
| **Company Websites (Newsroom / Cards / Footers)** | Direct HTTPS (home, `/about`, RSS/Atom feeds) | None | `1.0s`/host; respects `robots.txt`; 30-day cached identity cards (`company_profiles`) & feed URLs in `news.db`; footer CH numbers cached in `web_company_numbers.json`. | [signals/profile.py](../../src/cloudstaff_dev/signals/profile.py), [signals/news/sources.py](../../src/cloudstaff_dev/signals/news/sources.py), [signals/reader/](../../src/cloudstaff_dev/signals/reader/reader.py), [signals/registers/ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py) |
| **Careers Pages & 16 Public ATS Feeds** | Greenhouse, Lever (US/EU), Ashby, Workable, SmartRecruiters, BambooHR, Recruitee, Personio, Rippling, Pinpoint, Breezy, Teamtailor, Workday, UKG Pro/UltiPro, Paylocity, JobAdder + schema.org `JobPosting` + Playwright Chromium | None | `1.0s`/host; paged up to `MAX_PAGES=10`; snapshots stored in `news.db` (`job_snapshots`, `job_postings`). Requires one-time `playwright install chromium`. | [signals/jobs/careers.py](../../src/cloudstaff_dev/signals/jobs/careers.py) |
| **Adzuna GB Jobs API** *(trial only)* | `https://api.adzuna.com/v1/api/jobs/gb/search/{page}` | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | `2.5s`/req; strictly isolated in `<work>/adzuna.db` & `adzuna_coverage.{csv,json}`. **Prohibited from feeding grading without licence.** | [signals/jobs/adzuna.py](../../src/cloudstaff_dev/signals/jobs/adzuna.py) |
| **UK Companies House Bulk** | `https://download.companieshouse.gov.uk/en_output.html` (`BasicCompanyData-*-part*.zip`) | None | Monthly 7-part ZIP (~470 MB) cached in `REGISTERS/`. Also builds monthly `REGISTERS/ch_snapshots/companies-<date>.csv.gz`. | [signals/registers/filings.py](../../src/cloudstaff_dev/signals/registers/filings.py), [leads/industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py) |
| **UK Companies House PSC** | `https://download.companieshouse.gov.uk/en_pscdata.html` (`psc-snapshot-*.zip`, ~33 parts) | None | Daily ~2.6 GB snapshot cached in `REGISTERS/psc/` with derived `graph-<date>.pkl`, `names-<date>.json`, `records-<date>.json`, `corporate-<date>.csv.gz`. | [signals/registers/ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py), [leads/industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py) |
| **UK Companies House Official Stats** | `https://www.gov.uk/api/search.json` + `/api/content/...` (`Incorporated companies in the UK` `.xlsx`) | None | Quarterly release cached in `REGISTERS/ch_stats/` (`Table 1` & `Table 3`). | [leads/industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py) |
| **UK Companies House REST API (Officers)** | `https://api.company-information.service.gov.uk/company/{number}/officers` | `COMPANIES_HOUSE_API_KEY` (HTTP Basic) | `2.0s`/req (30/min vs 600/5min quota); `429` pauses `300s`; 30-day cache in `<work>/officers_cache.json`. GDPR-minimised (name/role/dates only). | [signals/registers/officers.py](../../src/cloudstaff_dev/signals/registers/officers.py) |
| **UK The Gazette Insolvency** | `https://www.thegazette.co.uk/insolvency/notice/data.feed` (Atom) | None | `1.5s`/req per matched UK company; stored in `news.db` (`registry_records`). | [signals/registers/filings.py](../../src/cloudstaff_dev/signals/registers/filings.py) |
| **AU ASIC Bulk Registers** | `https://data.gov.au/data/api/3/action/package_show` (`asic-companies`, `asic-business-names`) | None | Monthly ZIP (~150 MB) cached in `REGISTERS/`; stored in `news.db` (`registry_records`). | [signals/registers/filings.py](../../src/cloudstaff_dev/signals/registers/filings.py) |
| **England CQC Register** | `https://www.cqc.org.uk/about-us/transparency/using-cqc-data` (`HSCA_Active_Locations.ods`, `Deactivated_Locations.ods`) | None | Monthly `.ods` converted once (~3 min via `odfpy`) to `.csv` in `REGISTERS/cqc/`; per-list snapshots diffed in `<work>/cqc_snapshots/`. England only. | [signals/registers/cqc.py](../../src/cloudstaff_dev/signals/registers/cqc.py), [signals/registers/ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py) |
| **UK Find a Tender (OCDS)** | `https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages` | None | `4.0s`/page; respects `Retry-After` (+5s); day-by-day fallback on API cursor loops; monthly JSONL in `REGISTERS/fts/` (finalised after month-end + 2d). *(Contracts Finder unreachable from this network.)* | [signals/registers/contracts.py](../../src/cloudstaff_dev/signals/registers/contracts.py) |
| **England & Wales Charity Commission** | `https://ccewuksprdoneregsadata1.blob.core.windows.net/data/txt/publicextract.charity.zip` | None | Daily ~45 MB ZIP cached in `REGISTERS/charity/`. | [signals/registers/ownership.py](../../src/cloudstaff_dev/signals/registers/ownership.py) |
| **Local Ollama / Qwen LLM** | `http://localhost:11434` (`GET /api/tags`, `POST /api/chat`) | None (strictly local for resume PII privacy) | Default model `qwen3.5:4b` (`think=False`, `num_ctx=4096`); exponential backoff retries; append-only SHA-256 cache (`qwen_cache.jsonl`). | [Client Extraction (CS Jobs)/qwen_client.py](../../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py), [review_suggestions.py](../../Client%20Extraction%20%28CS%20Jobs%29/review_suggestions.py) |
| **UB Reason LLM File-Exchange** | Local JSON request/response handoff (`artifacts/llm/`) | None (`llm_backend = "file_exchange"`) | Character-budget batches (`40,000` chars); SHA-1 cache (`artifacts/llm/classification/cache.jsonl`); schema-checked by `validate_response.py`. Local MiniLM embeddings cached in `.npz`. | [reference_code/UB Reason categorizing/ub_reason_categorization.ipynb](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb) |

### 3.2 SQLite Database Schemas

#### Main Scraper Database (`news.db`, WAL mode)

Each lead list maintains an isolated `<LOCAL>/work/lead_lists/<list>/news.db`; general company and segment runs share `<LOCAL>/work/signals/news.db`. Core tables are created by `Store` ([signals/store.py](../../src/cloudstaff_dev/signals/store.py)); extension tables are created lazily by their owning submodules.

| Table | Primary Key | Key Columns | Owner Module |
|---|---|---|---|
| `companies` | `company_id` | `name, domain, location, country, aliases, context, lookback_days, feed_url, feed_checked_at` + migrated `ticker, ambiguous, employees` | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `articles` | `(company_id, dedupe_key)` | `source, title, url, publisher, published_at, summary, match_score, category, first_seen_at` (idx `ix_articles_company`) | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `source_coverage` | — (idx `ix_cov`) | `company_id, source, window_start, window_end, checked_at, status, n_results, n_kept, error` | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `company_profiles` | `company_id` | `status, built_at, data` (30-day JSON website identity card) | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `article_texts` | `(company_id, dedupe_key)` | `final_url, status, method, chars, text, published, author, error, read_at` + migrated `meta` (JSON location) | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `segments` | `segment_id` | `industry_group, industry_sector, country, extra_terms, exclude_terms, lookback_days` | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `segment_articles` | `(segment_id, dedupe_key)` | `source, query_theme, title, url, publisher, published_at, summary, first_seen_at, publisher_url, title_key, direct_url` (idx `ix_seg_articles`, `ix_seg_title`) | [signals/store.py](../../src/cloudstaff_dev/signals/store.py) |
| `nlp_articles` | `dedupe_key` | `text_hash, model_version, computed_at, entities, events, zeroshot, zs_scope, embedding` (384-d float32 BLOB) | [signals/news/nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py) |
| `nlp_event_probs` | `(company_id, dedupe_key)` | `version, probs` (JSON class probabilities from mpnet `EventClassifier`) | [signals/news/nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py) |
| `job_snapshots` | `(company_id, checked_at)` | `status, method, careers_url, board_url, n_open, n_30d, n_dated, departments, note` | [signals/jobs/careers.py](../../src/cloudstaff_dev/signals/jobs/careers.py) |
| `job_postings` | `(company_id, posting_key)` | `title, department, location, posted_at, url, first_seen, last_seen` | [signals/jobs/careers.py](../../src/cloudstaff_dev/signals/jobs/careers.py) |
| `registry_records` | `(company_id, register, checked_at)` | `status, reg_id, matched_by, data` (JSON ASIC / Companies House / Gazette record) | [signals/registers/filings.py](../../src/cloudstaff_dev/signals/registers/filings.py) |

#### Isolated Trial Database (`adzuna.db`)

Managed by [signals/jobs/adzuna.py](../../src/cloudstaff_dev/signals/jobs/adzuna.py) — explicitly forbidden from sharing `news.db` (hard-checked in code):
- `adzuna_checks` — PK `(company_id, checked_on, query)`: `near, status, n_total, n_returned, pages, note, max_days`.
- `adzuna_ads` — PK `(company_id, ad_id)`: `match, title, employer, location, created, category, contract_time, url, query, first_seen, last_seen`.

### 3.3 Caching, Incremental Windows & Article Reader Notes

- **Incremental coverage (`mode="auto"`):** `source_coverage.covered_span()` triggers full backfill on first run or expanded lookback; otherwise fetches `last_end - 2 days` (`OVERLAP_DAYS = 2`). Distinguishes `"None"` (checked, nothing found) from `""` (not checked).
- **Article reader ([signals/reader/](../../src/cloudstaff_dev/signals/reader/reader.py)):** Non-raising `read_article(url)` decodes Google News URLs, honours `robots.txt`, runs 3-tier extraction (JSON-LD `articleBody` → paragraph density → meta description, `MIN_CHARS=300`, `MAX_CHARS=40000`). `Store` skips `ok` and `blocked_robots` forever and retries transient failures after 7 days.

---

## 4. Reference Lookup Tables & Manual Overrides

### 4.1 Repo-Tracked Shared Reference Tables (`references/`)

| File | Rows | Key Columns | Purpose & Owner |
|---|---:|---|---|
| [references/mystaff_industry/industry_mapping.csv](../../references/mystaff_industry/industry_mapping.csv) | 172 | `source_field, raw_value, status, industry_group, industry_sector, borderline_alternative, note` | Canonical mapping of HubSpot (`Industry Hubspot`, 104 mapped + 3 unclassified) and MyStaff fallback (`Industry Roll Up`, 59 mapped + 6 placeholder) into **18 industry groups / 6 sectors**. Loaded & strictly validated at import by [common/industry.py](../../src/cloudstaff_dev/common/industry.py). Docs: [mystaff_industry/README.md](../../references/mystaff_industry/README.md). |
| [references/mystaff_industry/uk_sic_to_industry_group.csv](../../references/mystaff_industry/uk_sic_to_industry_group.csv) | 101 | `sic_prefix, industry_group, note` | Longest-prefix crosswalk from 2–5 digit UK SIC 2007 codes to the 18 MyStaff groups (10 intentionally blank prefixes: agriculture, holding, non-trading, households, dormant). Used by [leads/industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py). |
| [references/staffcentral_jp_category/departments.csv](../../references/staffcentral_jp_category/departments.csv) | 41 | `department (JP Category, after imputation), staff` | Canonical post-imputation Staff Central department list with staff counts. Docs: [staffcentral_jp_category/README.md](../../references/staffcentral_jp_category/README.md). |
| [references/staffcentral_jp_category/department_sources.csv](../../references/staffcentral_jp_category/department_sources.csv) | 5 | `department source, staff, share` | Audit breakdown of how staff departments were populated (`JP Category`, imputed steps 1–3, or `Unknown`). |
| [references/staffcentral_jp_category/jp_category_merges.csv](../../references/staffcentral_jp_category/jp_category_merges.csv) | 4 | `JP Category (as in StaffCentral), grouped into` | Pre-imputation category merge table (`Design & Multimedia`, `Technical Support Services`, `Ecommerce IT`, `Coworker` → blank). Owned by [Client Propensity/config.py](../../Client%20Propensity/config.py). |
| [references/staffcentral_jp_category/jp_category_imputation_lookup.csv](../../references/staffcentral_jp_category/jp_category_imputation_lookup.csv) | 1,356 | `step, value, most common JP Category, share, staff with known category, used to impute, rule` | 3-step majority-vote lookup (`JP Title` → normalized `Designation` `n>=5, share>=60%` → old `Department` `n>=10, share>=80%`). Auto-regenerated on every `Client Propensity` `write_excel=True` run ([step5_output.py](../../Client%20Propensity/mi_pipeline/step5_output.py)); provenance in [run_info.txt](../../references/staffcentral_jp_category/run_info.txt). |
| [src/cloudstaff_dev/signals/segments/segment_sources.csv](../../src/cloudstaff_dev/signals/segments/segment_sources.csv) | 81 | `industry_group, country, name, site, type, feed_url, notes` | Curated trade press, industry bodies, regulators, statistics, and research domains across AU/NZ/UK/IE/all (32 with direct RSS/Atom `feed_url`). |

### 4.2 Lead-List Config & Manual Override CSVs

Each lead list under `Marketing Intelligence/lead_lists/<name>/` (active list: `apollo_emea`) combines a TOML config with 4 version-controlled human-override CSVs:

| File | Stage Applied | Key Columns | Behaviour / Precedence |
|---|---|---|---|
| [list.toml](../../Marketing%20Intelligence/lead_lists/apollo_emea/list.toml) | All steps | `[markets.*]`, `steps`, `registers`, `target_codes`, `service_lines`, `subsectors`, `supplier_groups` | Declarative list config loaded by [leads/config.py](../../src/cloudstaff_dev/leads/config.py); drives `python -m cloudstaff_dev.leads run <list>`. |
| [overrides.csv](../../Marketing%20Intelligence/lead_lists/apollo_emea/overrides.csv) | Collection (`prepare`) | `company_name, aliases, context, ambiguous, note` | Overwrites auto-derived aliases/context/ambiguity flags in `<work>/companies.csv` and `parents.csv` before scraping ([leads/prepare.py](../../src/cloudstaff_dev/leads/prepare.py)). |
| [event_overrides.csv](../../Marketing%20Intelligence/lead_lists/apollo_emea/event_overrides.csv) | Grading (`collected` / `events`) | `company_name, headline_starts_with, category, labelled_by, reviewed_on, reason` | Overrides scraper category on lead/parent articles, sets `signal_confidence = "reviewed"` (`factor = 1.0`), and applies to the entire 30-day event group (setting `"Other / Unclassified"` drops the group). |
| [manual_events.csv](../../Marketing%20Intelligence/lead_lists/apollo_emea/manual_events.csv) | Grading (`collected`) | `company_name, date, category, headline, url, publisher, labelled_by, labelled_on, note` | Injects missed events at full strength (`factor = 1.0`) alongside register events; competes for `news_signal` and participates in `news_compound`. |
| [register_match_reviews.csv](../../Marketing%20Intelligence/lead_lists/apollo_emea/register_match_reviews.csv) | Grading (`enrich`) | `company_name, source, notice, verdict, reviewed_by, reviewed_on, note` | Name-only CQC / Find a Tender matches score with a `"Check match"` flag until `verdict = "confirmed"` (clears flag) or `"rejected"` (drops match). |

> **Runtime fixture coupling note:** [Marketing Intelligence/account_priority/fixtures/scoring_settings.json](../../Marketing%20Intelligence/account_priority/fixtures/scoring_settings.json) serves both as a Golden Test fixture and as the default `--settings` file loaded by [signals/news/classify.py](../../src/cloudstaff_dev/signals/news/classify.py) (`load_settings()`).

---

## 5. Cross-Project Data Lineage

### 5.1 End-to-End Flow Diagram

```mermaid
flowchart LR
    subgraph INT["Internal Exports (PROJECTS/Data & Project Data)"]
        MS["MyStaff Exports (CONFIDENTIAL Mystaff*.xlsx)"]
        SC["Staff Central (Engagement List & Staff Report)"]
        HS["HubSpot Core Report (.xlsx)"]
        AP["Apollo Contact CSVs (inputs/apollo/)"]
        YG["Yoga / Growth-Opp Research (.csv / .xlsx)"]
        CV["Candidate Tracker Resumes (.xlsx)"]
        UB["PB-4108, Attendance, Late Payments & NPS"]
    end

    subgraph EXT["External APIs & Public Registers (LOCAL/cache/registers)"]
        NEWS["Google/Bing RSS, GDELT & Company Newsrooms"]
        JOBS["Careers Pages, 16 ATS Feeds & Playwright"]
        REGS["CH Bulk, PSC, Officers API, Gazette, ASIC, CQC, FtS, Charity"]
    end

    subgraph UP["Upstream Analytics & Extractors"]
        PROP["Client Propensity (mi_pipeline + client_size.py)"]
        CEXT["Client Extraction (CS Jobs + Ollama Qwen)"]
        SIG["cloudstaff_dev.signals (Company & Segment Modes)"]
        TREND["cloudstaff_dev.leads trends (UK CH + PSC)"]
        ICP_P["ICP Analytics (icp_pipeline)"]
        CGP["client_growth_project (prep + ESP + ICP)"]
        CHURN["Churn Analysis & Disengagement"]
    end

    subgraph MI["Marketing Intelligence Outputs & Dashboards"]
        AP_PIPE["Account Priority (format_priority_data.ipynb)"]
        LG_PIPE["Lead Grading (cloudstaff_dev.leads grade)"]
        DASH_AP["Account Priority HTML Dashboard"]
        DASH_LG["Lead Grades HTML Dashboard & Excel/CSV"]
    end

    subgraph OTHER["Standalone Dashboards, Workbooks & Repo Refs"]
        DASH_ICP["ICP Analytics HTML & 16-Sheet Workbook"]
        DASH_CGP["Client Growth HTML & QA Excel Workbooks"]
        DASH_CH["Churn Warning Signs & Outlook HTML"]
        REF["Repo references/staffcentral_jp_category/"]
    end

    MS --> PROP
    SC --> PROP
    YG --> PROP
    PROP -->|"Propensity_Extract_*.csv (inputs/propensity/)"| AP_PIPE
    PROP -->|"prospect_profiles_by_size.csv"| LG_PIPE
    PROP -->|"Auto-writes JP lookup CSVs"| REF

    CV --> CEXT
    CEXT -->|"competitor_clients.csv (COMPETITOR_MAP)"| LG_PIPE

    MS --> AP_PIPE
    HS --> AP_PIPE
    AP_PIPE -->|"priority_company_info_combined.xlsx"| LG_PIPE
    AP_PIPE -->|"cs_staff_current override"| PROP
    AP_PIPE -->|"account_priority_dashboard_data.json"| DASH_AP

    AP --> SIG
    NEWS --> SIG
    JOBS --> SIG
    REGS --> SIG
    SIG -->|"collected/{list}/*.csv & news.db"| LG_PIPE
    SIG -->|"outputs/segments/industry_trend.csv"| LG_PIPE

    AP --> LG_PIPE
    SC -->|"Staff Report (RoleMatcher)"| LG_PIPE
    LG_PIPE -->|"lead_grades_{list}.json/.xlsx"| DASH_LG
    REGS --> TREND
    TREND -->|"industry_trends.json"| DASH_LG

    MS --> ICP_P
    SC --> ICP_P
    YG --> ICP_P
    ICP_P --> DASH_ICP

    MS --> CGP
    SC --> CGP
    CGP --> DASH_CGP

    MS --> CHURN
    SC --> CHURN
    UB --> CHURN
    CHURN --> DASH_CH
```

*(Client-specific `Lickimat/` is intentionally omitted from the shared lineage above; it reads isolated Amazon FBA workbooks + 3PL warehouse CSVs and builds its own standalone HTML dashboard and 12 handoff CSVs.)*

### 5.2 Cross-Project Handoff Contracts

| Producer | Handoff Artifact | Location (`paths.py`) | Join Key(s) | Consumer(s) |
|---|---|---|---|---|
| `Client Propensity` (`step5_extract.py`) | `*_Propensity_Extract_{propensity_accounts,prospect_profiles,prospect_profiles_by_size,score_definitions}.csv` + `.xlsx` | `PROPENSITY_INPUTS` | `account_id` (`MS-<shortcode>`), `crm_company_id` (`str`), `profile_key` (`industry\|country[\|emp_band]`) | Account Priority (`format_priority_data.ipynb`), Lead Grading (`leads/internal.py`) |
| `Client Propensity` (`step5_output.py`) | `departments.csv`, `jp_category_imputation_lookup.csv`, `jp_category_merges.csv`, `department_sources.csv` | Repo [references/staffcentral_jp_category/](../../references/staffcentral_jp_category/README.md) | `JP Title`, `Designation`, `JP Category` | Documentation & downstream department audits |
| `Client Propensity` (`client_size.py`) | `client_size_<date>.csv` | `CLIENT_SIZE_OUT` | `shortcode` | `Client Propensity/mi_pipeline/step1_format.py` (for Apollo size profiles) |
| `Account Priority` (`format_priority_data.ipynb`) | `priority_company_info_combined*.xlsx` (`priority_list` sheet) | `ACCOUNT_PRIORITY_OUT` | `shortcode`, website domain, `account_id` | `Client Propensity` (`cs_staff_current`), `leads/internal.py` (existing-client gate) |
| `Client Extraction (CS Jobs)` (`export_client_map.py`) | `competitor_clients.csv` | `COMPETITOR_MAP` | `name_key`, website stem | `leads/events.py` (`prior_bpo_flag`) |
| `cloudstaff_dev.signals` (`export` + `registers/*`) | `company_summary.csv`, `signal_events.csv`, `cqc_*.csv`, `contract_awards.csv`, `ownership.csv`, `officers.csv` | `lead_list(name)["collected"]` | `company_id` (`apollo-<id>` / `parent-<domain>`) | `leads/collected.py`, `leads/events.py`, `leads/enrich.py` |
| `cloudstaff_dev.signals` (`segment export`) | `industry_trend.csv` | `SEGMENTS_OUT` | `(industry_group, country)` / `ALL` | `leads/internal.py` (context), future Account Priority `ENRICHMENT_MODE="live"` |
| `cloudstaff_dev.leads` (`trends`) | `industry_trends.json` | `INDUSTRY_TRENDS_OUT` | UK SIC → 18 MyStaff groups | `dashboards/build.py` (injected as `data["trends"]` into `lead_grades.html`) |
| Shared `Data/` (`Staff Report with Details*.xlsx`) | Latest Staff Central JP title report | `paths.staff_report()` | `JP Title (All)` (via MiniLM), `CSID` | `common/roles.py` (Lead Grading hiring filter), `Churn Analysis`, `Adhoc` |
