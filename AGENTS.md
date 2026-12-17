# AGENTS.md — Repository Guide for Coding Agents (`cloudstaff_dev`)

> Agent-agnostic entry point aligned with [`CLAUDE.md`](CLAUDE.md).

## Start Here
1. **Routing Hub:** Read [`reference_code/README.md`](reference_code/README.md) first to locate existing data sources, business rules, pipelines, models, and verified code snippets in `reference_code/catalog/`.
2. **Full Agent Instructions:** Read [`CLAUDE.md`](CLAUDE.md) for required commands, known traps, and conventions.
3. **Shared Package:** Reuse [`src/cloudstaff_dev/`](src/cloudstaff_dev/) (`common/`, `signals/`, `leads/`, `scoring/`, `dashboards/`) instead of duplicating helpers or importing legacy shims from `reference_code/`.

## Core Guardrails
- **No confidential data in git:** Code and docs only. Never commit client/staff exports, built HTML dashboards, SQLite databases, `.env` secrets, or real client/staff names or emails. Use `cloudstaff_dev.common.paths` (`PROJECTS` / `LOCAL`) for all external data.
- **Windows interpreter:** Always run commands with `.venv\Scripts\python.exe` (installed via `uv sync`).
- **Verify changes:** Run `.venv\Scripts\python.exe -m unittest discover -s tests -t . -v` after code edits, and `.venv\Scripts\python.exe .claude\skills\cs-dashboard\scripts\check_page.py <page.html>` after building HTML dashboards.
- **Check known divergences & data traps:** Before editing churn, growth, ICP, or MyStaff loaders, review [`reference_code/catalog/business_rules.md`](reference_code/catalog/business_rules.md#3-diverging--conflicting-rules-across-projects-side-by-side-matrix) and [`reference_code/catalog/data_sources.md`](reference_code/catalog/data_sources.md#22-critical-internal-data-nuances-agent-checklist).

## Quick Commands (Windows PowerShell)
```powershell
uv sync
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
.venv\Scripts\python.exe -m cloudstaff_dev.leads run apollo_emea --dry-run
.venv\Scripts\python.exe -m cloudstaff_dev.signals --help
```
