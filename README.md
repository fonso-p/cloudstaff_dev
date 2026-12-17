# cloudstaff_dev

Cloudstaff Data & Analytics projects. Code and documentation only: client and staff data never live in the repo.

> **Start Here — Code Reference:** New to the repo or starting a task? Open [`reference_code/README.md`](reference_code/README.md) for the quick-routing index to all data sources, canonical business rules & divergences, ETL pipelines, models, all 16 directories, and verified code snippets. Coding agents should also read [`CLAUDE.md`](CLAUDE.md) / [`AGENTS.md`](AGENTS.md).

## Layout

| Folder | What it is |
|---|---|
| [`src/cloudstaff_dev/`](src/cloudstaff_dev/) | The shared Python package (installed in the repo's `.venv`, so any notebook or script can `import cloudstaff_dev`) |
| ├ `common/` | Used by every project: `paths.py` (where every file lives), `company_keys.py` (company names, domains, Companies House numbers), `industry.py` (industry groups), `jp_titles.py`, `roles.py`, `env.py` (API keys) |
| ├ `signals/` | Collectors that work for any company list: news (`news/`), careers pages and Adzuna (`jobs/`), Companies House, PSC, CQC, Find a Tender, charities (`registers/`), sector news (`segments/`), article text (`reader/`). CLI: `python -m cloudstaff_dev.signals` |
| ├ `leads/` | Lead lists: prepare → collect → grade → page, the same code for every list. Each list is a folder, `Marketing Intelligence/lead_lists/<name>/` (`list.toml` + hand-kept CSVs). CLI: `python -m cloudstaff_dev.leads` |
| ├ `scoring/` | The Priority Score (`priority.py`), shared by the Account Priority notebook and lead grading |
| ├ `dashboards/` | One builder for the Marketing Intelligence pages (`build.py`) and their templates |
| └ `hubspot_db/` | HubSpot SQL Server mirror extractor into monthly Parquet files (`paths.LOCAL/hubspot_db`). CLI: `python -m cloudstaff_dev.hubspot_db` |
| [`Marketing Intelligence/`](Marketing%20Intelligence/README.md) | Account Priority Dashboard (notebook, rules), lead lists (per-list hand-kept CSVs, grading docs), and historical `archive/` |
| [`News Scraper/`](News%20Scraper/README.md) | Documentation and accuracy checks (`eval/`) for `cloudstaff_dev.signals` |
| [`Client Propensity/`](Client%20Propensity/README.md), [`ICP/`](ICP/DOCUMENTATION.md), [`client_growth_project/`](client_growth_project/README.md), [`Churn Analysis/`](Churn%20Analysis/churn_analysis_readout.md), [`Disengagement/`](Disengagement/data_dictionary.md), [`Client Extraction (CS Jobs)/`](Client%20Extraction%20%28CS%20Jobs%29/CLAUDE.md), [`Lickimat/`](Lickimat/README.md), `Adhoc/` | Analytics, modeling, and client-specific projects (see [`projects_map.md`](reference_code/catalog/projects_map.md) for all 16 directory cards) |
| [`references/`](references/README.md) | Shared reference data (industry mapping, UK SIC crosswalk, JP categories) |
| [`reference_code/`](reference_code/README.md) | **Code Reference Hub** (`README.md` + 6-file `catalog/`), UB Reason NLP/LLM reference project, and backward-compatibility shims (`company_keys.py`, `JP_titles_cat_cleaning/jp_titles.py` re-exporting `cloudstaff_dev.common`) |
| [`.claude/`](.claude/skills/cs-dashboard/SKILL.md) | Repo-root `cs-dashboard` skill (Design System `tokens.css`, logo, `build_dashboard.py`, `check_page.py`) |
| `tests/` | Unit tests: `.venv/Scripts/python.exe -m unittest discover -s tests -t .` |
| [`data_engineering/`](data_engineering/CATALOG.md) | Python rebuilds of 10 Churn/Ops Excel workbooks (`absences`, `client_nps`, `client_summary`, `coaching_logs`, `late_payments`, `ncns`, `pb4108`, `staff_nps`, `staffcentral`, `tardiness`), churn SQL queries, and the [`hubspot/`](data_engineering/hubspot/HANDOFF.md) email threading, PII scrubbing, labelling UI, explorer, and Tier-1 ML pipeline |
| [`CLAUDE.md`](CLAUDE.md), [`AGENTS.md`](AGENTS.md) | Repo-wide coding agent instructions pointing to `reference_code/README.md` and guardrails |

## Where data lives (`src/cloudstaff_dev/common/paths.py`)

| Root | Path | What |
|---|---|---|
| `PROJECTS` | OneDrive `Desktop/Projects` (override: `CS_PROJECTS_DIR`) | What people open and share: each project's inputs, outputs and built dashboards |
| `LOCAL` | `~/cloudstaff_data` (override: `CS_LOCAL_DIR`) | Not synced: public register downloads (`cache/registers`, ~3.6 GB), model caches, SQLite databases (`work/`) |

Marketing Intelligence's folder (`Projects/Marketing Intelligence Priority/`):

```
inputs/       written by people or other projects   apollo/<region>/, hubspot/, mystaff/, propensity/ (Client Propensity's extract)
outputs/      written only by MI code                 account_priority/, lead_grades/<list>/, collected/<list>/, segments/, industry_trends/
dashboards/   built HTML pages, dated                 EMEA_Lead_Grades/, Account_Priority/
archive/      kept for reference, read by nothing     experiments/, mock/
```

API keys go in the repo-root `.env` (git-ignored; see `.env.example`).

## Setup

`uv sync` installs every dependency group and the package itself (editable). Playwright's browser, once:
`.venv/Scripts/python -m playwright install chromium`.
