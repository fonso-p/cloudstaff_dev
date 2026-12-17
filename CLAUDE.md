# CLAUDE.md — Coding Agent Instructions (`cloudstaff_dev`)

## 1. Start Here Before Writing Code
Check [`reference_code/README.md`](reference_code/README.md) first before writing data loaders, defining business metrics, or building utilities. It routes directly to the 6-file engineering catalog (`reference_code/catalog/`):
- **Data paths, schemas & lineage:** [`reference_code/catalog/data_sources.md`](reference_code/catalog/data_sources.md)
- **Canonical business rules, divergences & gotchas:** [`reference_code/catalog/business_rules.md`](reference_code/catalog/business_rules.md)
- **Pipelines, CLIs, builders & QA:** [`reference_code/catalog/data_engineering.md`](reference_code/catalog/data_engineering.md)
- **Models, survival, NLP & evals:** [`reference_code/catalog/analysis_and_modeling.md`](reference_code/catalog/analysis_and_modeling.md)
- **All 16 directories map:** [`reference_code/catalog/projects_map.md`](reference_code/catalog/projects_map.md)
- **Verified copy-pasteable recipes:** [`reference_code/catalog/code_snippets.md`](reference_code/catalog/code_snippets.md)

## 2. Canonical Shared Package (`src/cloudstaff_dev/common/`)
Always import from the editable `cloudstaff_dev` package — **never** hardcode OneDrive/Desktop paths, duplicate industry tables, or import from legacy shims in `reference_code/` or `references/`:
- `cloudstaff_dev.common.paths` — `PROJECTS`, `LOCAL`, `SHARED_DATA`, `lead_list()`, `newest()`, `staff_report()`, `ensure()`
- `cloudstaff_dev.common.env` — `get()`, `read_env()` (env vars first, repo-root `.env` fallback)
- `cloudstaff_dev.common.company_keys` — `clean_name()`, `name_key()`, `core_name()`, `root_domain()`, `ch_number()`, `split_renamed()`
- `cloudstaff_dev.common.industry` — `classify()`, `classify_frame()`, `unrecognised()`, `INDUSTRY_GROUPS`, `INDUSTRY_SECTOR`
- `cloudstaff_dev.common.jp_titles` — `strip_title()`, `backfill_jp()`
- `cloudstaff_dev.common.roles` — `RoleMatcher(paths.staff_report())`
- `cloudstaff_dev.scoring.priority` — live `SCORING` (`dashboard_v3`), `score_accounts()`, `xl_round()`

## 3. Hard Guardrails
- **Code and documentation only:** Never commit raw client/staff exports, SQLite `*.db` files, built HTML dashboards, `.env` secrets, or real client/staff names, emails, or shortcodes into git. Keep all external data under `paths.PROJECTS` or `paths.LOCAL`.
- **MyStaff alignment bug:** Newer MyStaff exports (`11092026`, `12142026`) had row-shifted `Industry Hubspot` / `Industry Roll Up` columns. Always strip ~1M empty trailing rows and run the alignment check ([`code_snippets.md §3.2`](reference_code/catalog/code_snippets.md#32-loading-mystaff-with-trailing-blank-strip--industry-alignment-bug-guard)).
- **CSV NA & ID traps:** Read scraper/scoring CSVs with `keep_default_na=False, na_values=[""]` (so literal `"None"` stays a string) and read ID columns (`shortcode`, `crm_company_id`, `CSID`, `Engagement ID`) as `dtype=str`.
- **Adzuna licensing:** `cloudstaff_dev.signals.jobs.adzuna` is a 14-day evaluation trial only; never feed Adzuna output into `news.db`, grading, or dashboards without a commercial licence.
- **Lickimat isolation:** `Lickimat/` is a single-client POC — keep its rules isolated from `cloudstaff_dev.common`.

## 4. Quick Commands (Windows PowerShell)
Always invoke Python via `.venv\Scripts\python.exe` (do not assume `python` is on `PATH`):

```powershell
# Install / sync editable package + all 4 dependency groups
uv sync
.venv\Scripts\python.exe -m playwright install chromium

# Unit test suite (57 tests, stdlib unittest, offline)
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v

# Signals & Lead Grading CLIs
.venv\Scripts\python.exe -m cloudstaff_dev.signals --help
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --dry-run

# Dashboards (MI & generic cs-dashboard skill)
.venv\Scripts\python.exe -m cloudstaff_dev.dashboards.build lead_grades --list apollo_emea --check
.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\check_page.py path\to\dashboard.html
```

See [`.claude/skills/cs-dashboard/SKILL.md`](.claude/skills/cs-dashboard/SKILL.md) before building or restyling any offline HTML dashboard.
