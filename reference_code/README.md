# Cloudstaff Dev — Code Reference & Engineering Hub

> **Start here (humans & coding agents).** Before writing a data loader, defining a business metric, or creating a utility in `cloudstaff_dev`, check the Quick-Routing Table below to jump directly to the canonical code, rules, and verified snippets in 1–2 hops.
>
> **Core Rule:** Code and documentation live in git; confidential client/staff exports, SQLite DBs, bulk registers, model caches, and built dashboards live outside git under `PROJECTS` and `LOCAL` ([`paths.py`](../src/cloudstaff_dev/common/paths.py)). Always run Python via `.venv\Scripts\python.exe` on Windows.

---

## Quick-Routing Table ("I need to...")

| I need to... | Jump to Catalog Section | Authoritative Repo File(s) |
|---|---|---|
| Find where MyStaff, Staff Central, HubSpot, Apollo, or register files live | [Data Sources §1–2](catalog/data_sources.md#1-storage-topology--environment-configuration) · [Snippets §1](catalog/code_snippets.md#1-paths--environment-setup) | [`paths.py`](../src/cloudstaff_dev/common/paths.py) · [`env.py`](../src/cloudstaff_dev/common/env.py) |
| Load MyStaff safely (blank-row strip + **alignment-bug guard**) or Staff Central / Apollo / HubSpot | [Data Sources §2.2](catalog/data_sources.md#22-critical-internal-data-nuances-agent-checklist) · [Snippets §3](catalog/code_snippets.md#3-loading-common-internal-exports) | [`ICP/step1_load.py`](../ICP/icp_pipeline/step1_load.py) · [`leads/apollo.py`](../src/cloudstaff_dev/leads/apollo.py) |
| Normalise company names, root domains, Companies House numbers, or renames | [Business Rules §1.3](catalog/business_rules.md#13-company-key-matching--normalization) · [Snippets §2.1](catalog/code_snippets.md#21-company-name-domain-register-number--rename-normalisation) | [`company_keys.py`](../src/cloudstaff_dev/common/company_keys.py) |
| Map industries (18 groups / 6 sectors, UK SIC) or clean/backfill JP Titles & Roles | [Business Rules §1.1–1.4](catalog/business_rules.md#1-canonical-shared-taxonomies--entity-rules) · [Snippets §2.2–2.4](catalog/code_snippets.md#22-canonical-18-group--6-sector-industry-taxonomy) | [`industry.py`](../src/cloudstaff_dev/common/industry.py) · [`jp_titles.py`](../src/cloudstaff_dev/common/jp_titles.py) · [`roles.py`](../src/cloudstaff_dev/common/roles.py) |
| Check Account Priority Score (`dashboard_v3`) or Lead Grading rules & tiers | [Business Rules §2.1–2.2](catalog/business_rules.md#21-account-priority--priority-score) · [Snippets §5](catalog/code_snippets.md#5-priority--lead-scoring) | [`priority.py`](../src/cloudstaff_dev/scoring/priority.py) · [`leads/rules.py`](../src/cloudstaff_dev/leads/rules.py) · [`BUSINESS_RULES.md`](../Marketing%20Intelligence/account_priority/BUSINESS_RULES.md) |
| Check churn, disengagement, active-seat, tenure, or milestone definitions | [Business Rules §2.5](catalog/business_rules.md#25-churn-stable-seat-churn-account-growth--disengagement) · [Snippets §3.5](catalog/code_snippets.md#35-event-driven-daily-headcount-timeline--held-milestones) | [`churn_analysis_readout.md`](../Churn%20Analysis/churn_analysis_readout.md) · [`Disengagement/data_dictionary.md`](../Disengagement/data_dictionary.md) |
| Resolve **diverging / conflicting definitions** across projects & avoid known gotchas | [Business Rules §3–4](catalog/business_rules.md#3-diverging--conflicting-rules-across-projects-side-by-side-matrix) | [`business_rules.md`](catalog/business_rules.md#41-critical-traps--known-gotchas) |
| Run `signals`, `leads`, registers (CH/PSC/CQC/FtS), or query `news.db` | [Data Eng §1.2–1.4](catalog/data_engineering.md#14-unified-cli-entry-points) · [Snippets §4](catalog/code_snippets.md#4-running-signals-registers--lead-grading-pipelines) | [`signals/__main__.py`](../src/cloudstaff_dev/signals/__main__.py) · [`leads/__main__.py`](../src/cloudstaff_dev/leads/__main__.py) · [`store.py`](../src/cloudstaff_dev/signals/store.py) |
| Trace cross-project data handoffs (Propensity → MI, Competitor CV map → Leads) | [Data Sources §5](catalog/data_sources.md#5-cross-project-data-lineage) | [`Client Propensity/DOCUMENTATION.md`](../Client%20Propensity/DOCUMENTATION.md) · [`lead_grading/README.md`](../Marketing%20Intelligence/lead_grading/README.md) |
| Pick a modeling, survival (`lifelines`), SHAP, fractional-logit, or lookalike template | [Analysis & Modeling §1–2](catalog/analysis_and_modeling.md#1-predictive-propensity--lookalike-modeling) · [Snippets §6](catalog/code_snippets.md#6-modeling-survival--statistical-helpers) | [`esp_models.py`](../client_growth_project/work/early_signal_prediction/esp_models.py) · [`step5_models_lookalikes.py`](../ICP/icp_pipeline/step5_models_lookalikes.py) |
| Reuse NLP, BERTopic/UMAP/HDBSCAN, MPNet classification, or local Ollama/Qwen | [Analysis & Modeling §3](catalog/analysis_and_modeling.md#3-nlp-embeddings-topic-modeling--llm-pipelines) · [Snippets §7](catalog/code_snippets.md#7-nlp-embeddings--llm-helpers) | [`signals/news/nlp.py`](../src/cloudstaff_dev/signals/news/nlp.py) · [`qwen_client.py`](../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py) |
| Build a Cloudstaff offline HTML dashboard or 8-gate QA Excel workbook | [Data Eng §4](catalog/data_engineering.md#4-dashboard--report-builders) · [Snippets §8](catalog/code_snippets.md#8-dashboards-excel-automation--verification) | [`dashboards/build.py`](../src/cloudstaff_dev/dashboards/build.py) · [`cs-dashboard/SKILL.md`](../.claude/skills/cs-dashboard/SKILL.md) · [`cs_xl.py`](../client_growth_project/.claude/skills/cs-data-analytics/scripts/cs_xl.py) |
| Run unit tests, headless browser checks, or offline eval harnesses | [Data Eng §5](catalog/data_engineering.md#5-testing-qa--verification-suites) · [Snippets §8.4](catalog/code_snippets.md#84-test-suite--offline-evaluation-commands) | [`tests/`](../tests/) · [`check_page.py`](../.claude/skills/cs-dashboard/scripts/check_page.py) · [`News Scraper/eval/`](../News%20Scraper/eval/) |
| Check Lickimat Amazon FBA replenishment & 3PL warehouse constraint rules | [Business Rules §2.8](catalog/business_rules.md#28-warehouse--inventory-rules-lickimat--client-specific-poc) · [Projects Map §13](catalog/projects_map.md#13-lickimat) | [`Lickimat/HANDOFF.md`](../Lickimat/HANDOFF.md) · [`CHANGE_warehouse_stock.md`](../Lickimat/CHANGE_warehouse_stock.md) |

---

## Catalog Directory

| Catalog File | Scope |
|---|---|
| [`catalog/data_sources.md`](catalog/data_sources.md) | `PROJECTS`/`LOCAL` storage roots, `.env` keys, internal exports, 17 external APIs/registers, `news.db`/`adzuna.db` schemas, `references/`, overrides, and Mermaid lineage diagram. |
| [`catalog/business_rules.md`](catalog/business_rules.md) | Canonical taxonomies (`industry`, `company_keys`, `jp_titles`, `roles`), domain rules across all 9 areas, badged 15-row divergence matrix, 14 critical gotchas, and P0–P2 consolidation roadmap. |
| [`catalog/data_engineering.md`](catalog/data_engineering.md) | `src/cloudstaff_dev/` architecture, unified CLIs, all 10 project ETL pipelines, entity matching/scraping/caching/overrides, HTML & Excel builders, and test/QA suites. |
| [`catalog/analysis_and_modeling.md`](catalog/analysis_and_modeling.md) | Every predictive, propensity, lookalike, survival (`lifelines`), churn, NLP, BERTopic/LLM, rule-scoring, and statistical methodology (targets, features, algorithms, QA, artifacts). |
| [`catalog/projects_map.md`](catalog/projects_map.md) | Uniform reference cards for **all 16 top-level directories** (status, purpose, entry points, docs, inputs/outputs, cross-project dependencies). |
| [`catalog/code_snippets.md`](catalog/code_snippets.md) | Verified copy-pasteable Python & CLI recipes covering `cloudstaff_dev` canonical APIs plus non-centralized loaders, modeling/SHAP/survival patterns, NLP/Ollama, and dashboard/Excel automation. |

---

## High-Level Repo Map (All 16 Top-Level Directories)

Full cards with inputs, outputs, and CLI commands live in [`catalog/projects_map.md`](catalog/projects_map.md).

| Directory | Status | Role | Catalog Card | Primary Local Doc |
|---|---|---|---|---|
| `src/cloudstaff_dev/` | Production | Shared Python package (`common`, `signals`, `leads`, `scoring`, `dashboards`, `hubspot_db`) | [§1](catalog/projects_map.md#1-srccloudstaff_dev) | [Root `README.md`](../README.md) |
| `references/` | Production | Canonical lookup CSVs (18-group industry, UK SIC crosswalk, JP Category imputation) | [§2](catalog/projects_map.md#2-references) | [`references/README.md`](../references/README.md) |
| `tests/` | Production | 57 stdlib `unittest` / `pytest` unit tests (zero network/DB deps) | [§3](catalog/projects_map.md#3-tests) | [`tests/`](../tests/) |
| `.claude/` | Production | Repo-root `cs-dashboard` skill, Design System `tokens.css`, logo, `check_page.py` | [§4](catalog/projects_map.md#4-claude) | [`cs-dashboard/SKILL.md`](../.claude/skills/cs-dashboard/SKILL.md) |
| `Marketing Intelligence/` | Active (+ Archived) | Account Priority v0.4, EMEA Lead Grading (`lead_lists/apollo_emea/`), and mock `archive/` | [§5](catalog/projects_map.md#5-marketing-intelligence) | [`Marketing Intelligence/README.md`](../Marketing%20Intelligence/README.md) |
| `News Scraper/` | Active | Docs, sample CSVs, and gold/synthetic eval harnesses for `cloudstaff_dev.signals` | [§6](catalog/projects_map.md#6-news-scraper) | [`News Scraper/README.md`](../News%20Scraper/README.md) |
| `Client Propensity/` | Active | Growth/expansion propensity (`propensity-v1.2`) + `client_size.py`; feeds Fit scores to MI | [§7](catalog/projects_map.md#7-client-propensity) | [`Client Propensity/README.md`](../Client%20Propensity/README.md) |
| `ICP/` | Active | Leak-free ICP cohorts, LR/LGBM benchmarks & Weighted Gower lookalikes (`icp-v1.0`) | [§8](catalog/projects_map.md#8-icp) | [`ICP/DOCUMENTATION.md`](../ICP/DOCUMENTATION.md) |
| `client_growth_project/` | Active | Client Growth Dashboard, Early Signal Prediction, ICP Growth Potential, Excel QA & nested skills | [§9](catalog/projects_map.md#9-client_growth_project) | [`client_growth_project/README.md`](../client_growth_project/README.md) |
| `Churn Analysis/` | Active (+ Reference) | Fractional-logit seat churn, Warning Signs/Outlook dashboards, stable-seat & 5+ growth (`reference code/` copies `Disengagement/`) | [§10](catalog/projects_map.md#10-churn-analysis) | [`churn_analysis_readout.md`](../Churn%20Analysis/churn_analysis_readout.md) |
| `Disengagement/` | Exploratory | Engagement EDA + `lifelines` KM/landmark/Cox survival & multi-age growth notebooks | [§11](catalog/projects_map.md#11-disengagement) | [`Disengagement/data_dictionary.md`](../Disengagement/data_dictionary.md) |
| `Client Extraction (CS Jobs)/` | Active | Rule + local Ollama/Qwen competitor-client extractor producing `COMPETITOR_MAP` | [§12](catalog/projects_map.md#12-client-extraction-cs-jobs) | [`CLAUDE.md`](../Client%20Extraction%20%28CS%20Jobs%29/CLAUDE.md) |
| `Lickimat/` | Client-Specific | Single-client Amazon FBA replenishment POC & 3PL warehouse constraint harness | [§13](catalog/projects_map.md#13-lickimat) | [`Lickimat/README.md`](../Lickimat/README.md) |
| `Adhoc/` | Exploratory | Last-12m APAC top roles notebook + architectural copy of Account Priority v0.4 | [§14](catalog/projects_map.md#14-adhoc) | [`top_roles_APAC.ipynb`](../Adhoc/Top%20roles%20APAC/top_roles_APAC.ipynb) |
| `reference_code/` | Active (Mixed) | This Code Reference Hub (`catalog/`), legacy `common/` shims, and UB Reason NLP/LLM project | [§15](catalog/projects_map.md#15-reference_code) | [`reference_code/README.md`](README.md) |
| `data_engineering/` | Active | Python rebuilds of 10 Excel workbooks + `hubspot/` email threading, PII scrubbing, labeler, explorer & Tier-1 ML pipeline | [§16](catalog/projects_map.md#16-data_engineering) | [`data_engineering/CATALOG.md`](../data_engineering/CATALOG.md) |

---

## Existing Contents of `reference_code/`

In addition to [`catalog/`](catalog/), `reference_code/` holds two preserved items:

1. **Backward-Compatibility Shims (Do NOT use in new code):**
   - [`company_keys.py`](company_keys.py) → thin re-export of [`cloudstaff_dev.common.company_keys`](../src/cloudstaff_dev/common/company_keys.py).
   - [`JP_titles_cat_cleaning/jp_titles.py`](JP_titles_cat_cleaning/jp_titles.py) ([notes](JP_titles_cat_cleaning/README.md)) → thin re-export of [`cloudstaff_dev.common.jp_titles`](../src/cloudstaff_dev/common/jp_titles.py).
   - *Why kept:* Two notebooks in `Churn Analysis/` (`client_growth_5plus.ipynb` and `stable_seat_churn.ipynb`) still add `reference_code/JP_titles_cat_cleaning` to `sys.path`. All new scripts and notebooks **must** import directly from `cloudstaff_dev.common.*`.
2. **UB Disengagement Reason Categorization (`UB Reason categorizing/`):**
   - [`UB Reason categorizing/ub_reason_categorization.ipynb`](UB%20Reason%20categorizing/ub_reason_categorization.ipynb) — 12-phase NLP/LLM disengagement note categorization pipeline (`all-MiniLM-L6-v2` embeddings, BERTopic UMAP+HDBSCAN, MMR cluster cards, outlier mini-themes, 2-stage file-exchange LLM taxonomy + deterministic form-tree fallback, Excel COM values-only backfill). See [Analysis & Modeling §3.2](catalog/analysis_and_modeling.md#32-ub-disengagement-reason-categorization-reference_codeub-reason-categorizing) and [Snippets §7.3–7.4](catalog/code_snippets.md#73-incremental-embedding-cache--bertopic-umaphdbscan--outlier-mini-themes).
   - Its `artifacts/`, `taxonomy/`, and `outputs/` subfolders are gitignored to protect staff/client text.
