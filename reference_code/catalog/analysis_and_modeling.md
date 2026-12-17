# Analysis & Modeling Catalog

> Complete technical inventory of every predictive model, survival/churn study, NLP/LLM pipeline, rule-based scoring engine, and analytical workflow across `cloudstaff_dev`.
>
> **Companion Catalog Docs** (in `reference_code/catalog/`): `projects_map.md` (all 16 top-level directories), `business_rules.md` (canonical rules & divergences), `data_sources.md` (inputs, APIs & lineage), `data_engineering.md` (ETL, scrapers & builders), `code_snippets.md` (copy-pasteable recipes).
>
> **Link convention:** All file links are relative to `reference_code/catalog/` (`../../` = repo root). Confidential raw data, trained model binaries, and built dashboards live outside git under `PROJECTS` (OneDrive/Desktop) and `LOCAL` (`~/cloudstaff_data`).

---

## Quick Lookup Index

| # | Area | Project / Module | Methodology / Algorithm | Primary Evaluation / QA | Primary Source |
|---|---|---|---|---|---|
| 1.1 | Propensity & Branching | `Client Propensity/` | Regularized `LogisticRegression` (9 models), `KaplanMeierFitter`, co-occurrence lift, partial-dependence / log-odds ablation | 5-fold `StratifiedKFold` / `StratifiedGroupKFold` ROC AUC (`0.63–0.87`), `dept_certain` sensitivity (`r = 0.92`) | [step4_propensity.py](../../Client%20Propensity/mi_pipeline/step4_propensity.py) |
| 1.2 | Client Sizing | `Client Propensity/` | Regex/FX-to-USD geometric-mean parser + ex-Cloudstaff seat adjustment | Review-flag QA sheets (`size_needs_review`, `size_not_in_client_data`) | [client_size.py](../../Client%20Propensity/client_size.py) |
| 1.3 | ICP Profiling & Lookalikes | `ICP/` | Wilson CIs, Fisher/chi-square, KM matrix, 2/3-way combos, LR + `LGBMClassifier` (12 pairs), Weighted Gower Lookalikes | 5-fold CV / `StratifiedGroupKFold`, `>=15` positives gate, 8 invariant tests | [step5_models_lookalikes.py](../../ICP/icp_pipeline/step5_models_lookalikes.py) |
| 1.4 | Early Signal Prediction | `client_growth_project/` | 8-model zoo (LR, Elastic Net, RF, `LGBMClassifier`, `XGBClassifier`, sigmoid calibration), SHAP, `statsmodels.Logit` | Expanding-window OOT backtest (2022–2025, ROC AUC `0.891`), 2,000-draw paired bootstrap, 6 QA/review reports | [esp_models.py](../../client_growth_project/work/early_signal_prediction/esp_models.py) |
| 1.5 | ICP Growth Potential | `client_growth_project/` | Per-region `statsmodels.Logit` (AMER vs APAC) + 4-group cohort profiling | 5-fold CV AUC + 8-gate `CSWorkbook` QA | [icp_growth_potential.ipynb](../../client_growth_project/notebooks/icp_growth_potential.ipynb) |
| 2.1 | Seat Churn & Outlook | `Churn Analysis/` | Fractional `Logit`, `LGBMRegressor` (`cross_entropy`), `XGBRegressor` (`reg:logistic`), exact secant pp attribution, client bootstrap | OOT split (2026 holdout AUC `0.69–0.71`), 5-fold new-client OOT, monthly rolling backtest, pre-build JSON verifiers | [churn_analysis_raw.ipynb](../../Churn%20Analysis/churn_analysis_raw.ipynb) |
| 2.2 | Stable-Seat Churn | `Churn Analysis/` | Stable-spell survival outcomes, Youden's J cutoff, Mann-Whitney U, `statsmodels` LRT (`logit`) | 400-draw client bootstrap AUC 95% CI, robustness check (`max-min <= 1`) | [stable_seat_churn.ipynb](../../Churn%20Analysis/stable_seat_churn.ipynb) |
| 2.3 | 1–2 Seat to 5+ Growth | `Churn Analysis/` | Poisson(1) Bayesian client bootstrap, `LogisticRegression`, `LGBMClassifier`, SHAP, 1→2 hazard curves | 5-fold `GroupKFold` + OOT split (AUC `0.73` for 1–2→5+; `0.62` for 1→2) | [client_growth_5plus.ipynb](../../Churn%20Analysis/client_growth_5plus.ipynb) |
| 2.4 | Disengagement & Survival | `Disengagement/` | `lifelines` `KaplanMeierFitter` (incl. Day-30/180 landmark), `CoxPHFitter`, `LogisticRegression`, `HistGradientBoostingClassifier` | `multivariate_logrank_test`, leak-free temporal split, Brier/AP/AUC/calibration, permutation importance | [SC_disengagement.ipynb](../../Disengagement/SC_disengagement.ipynb) |
| 3.1 | News NLP, Identity & Segments | `src/cloudstaff_dev/signals/` & `News Scraper/` | Regex + spaCy NER/dep-parse + MiniLM embeddings + DeBERTa zero-shot + MPNet `EventClassifier` + SetFit + Logistic combiner + Bayesian-shrunk trend | Gold event/identity harnesses (`eval_events.py`, `eval_identity.py`), blind `testset.py`, 1,210 synthetic headlines | [nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py) |
| 3.2 | UB Reason Categorization | `reference_code/UB Reason categorizing/` | `all-MiniLM-L6-v2` + `BERTopic` (`UMAP` + `HDBSCAN`) + MMR cards + `AgglomerativeClustering` + 2-stage LLM taxonomy + deterministic form-tree fallback | Strict JSON schema validator (`validate_response.py`), 3-layer validation (499 stratified, 100 blind note, 50 blind form), 1,339 gold labels | [ub_reason_categorization.ipynb](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb) |
| 3.3 | Competitor Client Extraction | `Client Extraction (CS Jobs)/` | Subtract-the-competitor regex + `SequenceMatcher` canonicalisation + local Ollama `qwen3.5:4b` structured JSON | Unfed holdout `accuracy_check.xlsx` (40 found + 10 none) + human-in-the-loop review sheets | [qwen_client.py](../../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py) |
| 4.1 | Priority, Lead & Market Scoring | `src/cloudstaff_dev/{scoring,leads}/` | Weighted composite (`dashboard_v3`), noisy-OR event compounding, stacked Act Now bonuses, UK Companies House + PSC trend estimation | Golden CSV/JSON regression tests (`format_priority_data.ipynb`), `tests/` unit tests, register reconciliation assertions | [priority.py](../../src/cloudstaff_dev/scoring/priority.py) |
| 4.2 | Statistical & Six Sigma Helpers | `client_growth_project/` | Python `scipy`/`numpy` + pure-JS stats engine (Wilson CI, Kruskal-Wallis, chi-square, I-MR, Cp/Cpk, DPMO) | Headless Chrome JS-vs-`scipy` parity check (`verify_stats.py`, tol `1e-6`, max diff `1.3e-12`) | [stats_helpers.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py) |
| 4.3 | Adhoc, Mock & Client Analytics | `Adhoc/`, `Marketing Intelligence/archive/`, `Lickimat/` | Conflict-blocking JP backfill, synthetic scoring benchmarks, 3-branch Amazon FBA replenishment & 3PL greedy allocation | Independent raw-to-output `verify.py` harnesses + planted test scenarios S0–S9 | [Lickimat/rules.py](../../Lickimat/rules.py) |

---

## 1. Predictive, Propensity & Lookalike Modeling

### 1.1 Client Propensity: Growth, Expansion & Branching (`Client Propensity/`)

Longitudinal client-level and 90-day snapshot propensity modeling (`propensity-v1.2`), feeding both Sales/AM scorecards and the Account Priority & EMEA Lead Grading Fit component.

- **Target / Outcome:**
  - *New-client models (last 5 years, `PS_TRAIN_YEARS = 5`):*
    - `p_growth`: Held `>= 5` concurrent seats for `>= 30` consecutive days within 365 days (`launch_bucket != "5+"`, `days_observed >= 395`).
    - `p_reach_10_730d`: Held `>= 10` seats within 730 days (`launch_size < 10`, `days_observed >= 760`).
    - `p_reach_20_1095d`: Held `>= 20` seats within 1,095 days (`launch_size < 20`, `days_observed >= 1125`; currently skipped — 12 < 15 positives gate).
    - `p_branch`: First hire into a non-launch department within 365 days (`days_observed >= 365`).
    - `size_profiles` (Apollo EMEA only): Same 5+/1y and 10+/2y targets augmented with ex-Cloudstaff `emp_band`.
  - *Existing-client 90-day snapshot models (`age >= 90d`, `seats > 0`, full 365d follow-up):*
    - `p_new_dept_12m` & `p_second_dept` (banded on 1-dept snapshots): Entering any never-held department in `(age, age + 365d]` with first-entry `> 180d` (`ORG_DEPT_LAUNCH_DAYS = 180` guards against staggered launches).
    - `p_seat_growth_12m` (workbook only): Net `seats(t + 365d) > seats(t)`.
    - `p_next_seat_milestone` (3 separate models): Held run `>= 5`, `>= 10`, or `>= 20` starting in `(t, t + 365d]` for snapshots currently at `1–4`, `5–9`, or `10–19` seats respectively.
  - *Descriptive branching (`step4_branching.py`):* Start-to-next department transitions + lift, time-to-branch survival, multi-department co-occurrence lift, and day-365 landmark growth vs churn comparison.
- **Features / Inputs:**
  - *Inputs:* SC Engagement List, MyStaff (`Industry Hubspot`/`Industry Roll Up`, region), StaffCentral (`CSID` role imputation via 3-step majority-vote cascade: JP Title → normalized Designation `n>=5, share>=60%` → old Department `n>=10, share>=80%`), optional Account Priority dashboard current seats (`cs_staff_current`), and parsed `client_size_*.csv`.
  - *New-client features (`PROFILE`):* `industry_fit` (18 groups with `<30` accounts rolled up to 6 sectors), `country`, `start_dept_grp` (top 12 + `Other`/`Unknown`), `launch_bucket` (`1-2`, `3-4`, `5+` at day 30), plus `emp_band` (`1-10`, `11-50`, `51-200`, `201+`) for `size_profiles`. Brand (`Cloudstaff`/`OptiBPO`) is explicitly excluded.
  - *Existing-client features:* `ORG_NUM = [age_years, log_seats, seat_change_180d, hires_180d, n_depts]` + `ORG_CAT = [industry_fit, country, start_dept_grp]`.
- **Algorithm / Library:**
  - `scikit-learn`: `ColumnTransformer([StandardScaler(num), OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=15)(cat)])` → `LogisticRegression(C=0.5, max_iter=5000)`.
  - Relative tertile banding (`np.quantile(p_cv, [1/3, 2/3])` → `Low`/`Medium`/`High`), peer lift `vs_peers = p / mean(p in same seat_band)`.
  - Explainability: partial-dependence marginal shift `factors()` (pp vs dataset mean) and per-account log-odds ablation `reasons()` (`logit(p(x)) - logit(p(x_ref))`, top-2 drivers `> 0.05`).
  - Next-department recommendation (`likely_next_dept` / `likely_next_dept_by_lift`): averaged `P(next_dept | held_dept)` renormalized over unheld departments (min 10 events, min 3% overall share for lift).
  - Descriptive branching: `lifelines.KaplanMeierFitter` (`BRANCH_DAYS = (180, 365, 730)`), co-occurrence matrix `P.T @ P` (`MIN_PAIR_N = 10`).
- **Evaluation / QA Method:**
  - 5-fold `StratifiedKFold` (new clients) and `StratifiedGroupKFold` grouped by `Shortcode` (existing snapshots), `random_state=7`, hard `PS_MIN_POSITIVES = 15` gate.
  - Reported CV ROC AUCs (2026-11-12 docs): `p_growth` **0.71** (~0.62 prospect-style; `0.57 → 0.68` with size), `p_reach_10_730d` **0.81** (`0.61 → 0.79` with size), `p_branch` **0.63**, `p_new_dept_12m` **0.70**, `p_second_dept` **0.67**, `p_seat_growth_12m` **0.69**, next-milestone **0.87** (`5+`), **0.75** (`10+`), **0.71** (`20+`).
  - `dept_certain == 1` sensitivity check verifies current-vs-historical StaffCentral engagement alignment (`r = 0.92`).
- **Key Artifacts / Outputs:**
  - `CLIENT_PROPENSITY_DATA/<as_of>_Client_Propensity_Scorecards.xlsx` (14 sheets).
  - `PROPENSITY_INPUTS/<as_of>_Propensity_Extract.xlsx` (8 sheets) + 4 CSVs (`propensity_accounts`, `prospect_profiles`, `score_definitions`, `prospect_profiles_by_size`) consumed by Account Priority & EMEA Lead Grading.
  - Repo reference tables regenerated in `references/staffcentral_jp_category/` (`jp_category_imputation_lookup.csv`, `departments.csv`, `department_sources.csv`, `jp_category_merges.csv`, `run_info.txt`).
- **Source Links:**
  - [Client Propensity/DOCUMENTATION.md](../../Client%20Propensity/DOCUMENTATION.md), [README.md](../../Client%20Propensity/README.md), [config.py](../../Client%20Propensity/config.py), [run_pipeline.py](../../Client%20Propensity/run_pipeline.py)
  - [step3_features.py](../../Client%20Propensity/mi_pipeline/step3_features.py), [step4_branching.py](../../Client%20Propensity/mi_pipeline/step4_branching.py), [step4_propensity.py](../../Client%20Propensity/mi_pipeline/step4_propensity.py), [step5_output.py](../../Client%20Propensity/mi_pipeline/step5_output.py), [step5_extract.py](../../Client%20Propensity/mi_pipeline/step5_extract.py), [Client Propensity.ipynb](../../Client%20Propensity/Client%20Propensity.ipynb)

---

### 1.2 Client Size & Revenue Extraction (`Client Propensity/client_size.py`)

Standalone text-to-numeric parser producing external company size/revenue brackets for `Client Propensity` and Apollo lead sizing.

- **Target / Outcome:** Structured USD annual revenue (`revenue_usd`, 10 ZoomInfo-style brackets `<$1M`..`$1B+`) and headcount (`employees`, 8 LinkedIn/Apollo bands `1-10`..`10,001+`, pooled to 4 modeling bands `1-10`, `11-50`, `51-200`, `201+`).
- **Features / Inputs:** Free-text `Revenue`, `Employees`, `Offices`, `Client shortcode` from `YOGA_INPUTS/*-growth-opportunity-*.csv` (AMER/APAC), joined with latest MyStaff, `priority_company_info_combined*.xlsx`, and `*_propensity_accounts.csv`.
- **Algorithm / Library:** Pure Python regex + geometric mean `sqrt(lo * hi)` (`<X -> X/2`, `X+ -> X`), skipping years/FY/%/office counts; bare `$` disambiguated by HQ country and converted via fixed 12-currency `FX_TO_USD` table; `NOT_REVENUE` filter drops GCI/GCV/AUM/property sales volume.
  - *Known gotcha:* In `Client Propensity/mi_pipeline/step3_features.py`, ex-Cloudstaff sizing uses `(employees - peak_seats).clip(lower=1)`, which can misplace large clients with `peak_seats >= employees` into `1-10` (fixed to `NaN`/`Unknown` in `ICP/icp_pipeline/step3_cohorts.py`).
- **Evaluation / QA Method:** Automated `needs_review` flags (onshore-only, parent/group figure, includes Cloudstaff/offshore, defunct/acquired, wide spread `>5x`, `NOT_REVENUE`, revenue/employee outside `$15k–$2M`) written to `size_needs_review` and `size_not_in_client_data` workbook tabs.
- **Key Artifacts / Outputs:** `CLIENT_SIZE_OUT/client_size_<date>.csv` and `clients_with_size_<date>.xlsx` (4 sheets).
- **Source Links:** [Client Propensity/client_size.py](../../Client%20Propensity/client_size.py)

---

### 1.3 ICP Analytics: Cohort Profiling, Propensity & Weighted Gower Lookalikes (`ICP/`)

*(Note: `ICP/` and `tests/test_icp_pipeline.py` are currently untracked in git.)* Leak-free, survivorship-bias-guarded Ideal Customer Profile analysis (`icp-v1.0`) answering who scales from `1–3` to `5+`/`20+` and `5–9` to `20+` seats over 6/12/18/24 months.

- **Target / Outcome:**
  - **Cohort A (`1-3 -> 5+`) & Cohort B (`1-3 -> 20+`):** Accounts starting `>= 2021-01-01` holding 1–3 seats consecutively through day 60 (`seats_d30 in [1,3]`, `seats_d60 in [1,3]`, `max_seats_0_60d <= 3`, `min_seats_30_60d >= 1`; anchor `t0 = start_date + 60d`), reaching a `>=30d` held run at `5+` or `20+` within `h in {6, 12, 18, 24}` months after `t0`.
  - **Cohort C (`5-9 -> 20+`, dual grain):** Accounts holding a consecutive `>=60d` spell strictly in `[5, 9]` seats without ever holding `20+` before `qual_date = spell_start + 60d` (`>= 2021-01-01`), reaching `>=30d` held `20+` within `h in {6, 12, 18, 24}` months. Client grain (first spell) drives headline rates/profiles; 90-day snapshot grain drives propensity models.
  - **Lookalike Ranking:** Similarity `[0–100]` and `combined_icp_index = 0.5 * (24m_propensity_pct * 100) + 0.5 * lookalike_score` for active `1-3` and `5-9` clients against confirmed `<=24m` historical winners.
- **Features / Inputs:**
  - *Inputs:* `Engagement List 12092026.xlsx` (8-step external cleaner + `cloudstaff_dev.common.jp_titles.backfill_jp`), `CONFIDENTIAL Mystaff 12142026.xlsx` (protected by automated industry-alignment guard falling back to `10052026.xlsx` via `cloudstaff_dev.common.industry.classify_frame`), and `*-growth-opportunity-*.xlsx` (AMER/APAC size/revenue/strategic tier). Pinned `AS_OF_DATE = "2026-12-09"`.
  - *Core Layer features (zero survivorship bias, used in ML models):*
    - `1-3`: `industry_fit`, `country`, `custom_division_grp`, `start_jp_category_grp`, `seats_d60`, `n_depts_cur`, `added_seat_in_60d`, `early_leaver_in_60d`.
    - `5-9`: same 4 categoricals + `log_seats`, `age_years`, `months_in_5_9`, `seat_change_180d`, `hires_180d`, `replacements_180d` (hires within 62d of prior exit), `n_depts_cur`.
  - *Size Layer features (evaluated strictly within `has_size == True` researched clients):* audit-hardened ex-CS `emp_band`, `revenue_band`, `strategic_tier_clean`.
- **Algorithm / Library:**
  - *Statistical profiling (`step4_profiles.py`):* Wilson 95% CIs, two-sided Fisher exact (`expected < 5`) / continuity-corrected chi-square (`n_in >= 20, n_out >= 20`), `lifelines.KaplanMeierFitter` 5-dimension segment matrix (`>=15` at risk), systematic 2- and 3-way combo discovery (17 specs for `1-3 -> 5+`, 4 for `5-9 -> 20+`), and post-60d department expansion paths.
  - *Propensity models (`step5_models_lookalikes.py`):* Evaluates 12 `(cohort x horizon)` pairs (hard `MIN_POSITIVES_FOR_MODEL = 15` gate skips `1-3 -> 20+` as `"Descriptive only"`). Primary: `StandardScaler` + `OneHotEncoder(min_frequency=15)` + `LogisticRegression(C=0.5, max_iter=5000)`. Benchmark: `LGBMClassifier(n_estimators=120, lr=0.04, num_leaves=15, min_child_samples=15, subsample=0.8, colsample_bytree=0.8)` on identical folds.
  - *Weighted Gower Lookalike Matcher (`compute_gower_lookalikes`):* Missing-safe weighted similarity over mutually valid features (weights: `industry_group` 2.5, `custom_division` 2.0, `start_jp_category` 2.0/1.5, `country` 1.5, `seats_band_num` 1.5, `emp_band_ord` 1.5, `industry_sector` 1.0, `n_depts_cur` 1.0/1.5, `revenue_band_ord` 1.0, plus `hires_180d` 1.0 for 5–9). Excludes self-matches, requires `>=3` shared non-Unknown Core traits, aggregates top-K dynamically (`k_eff` 2–5), assigns `Strong Match` (`>= max(60, p80)`), `Moderate Match` (`>= max(45, p40)`), `Low Match`, or `Not Scored`.
- **Evaluation / QA Method:**
  - Strict right-censoring (`obs_days_after_t0 >= horizon_days + 30`), 5-fold `StratifiedKFold` (1–3) / `StratifiedGroupKFold` by `shortcode` (5–9, reporting both snapshot AUC and client-aggregated `cv_auc_client_lr`).
  - **8 automated invariant & audit regression tests** in [tests/test_icp_pipeline.py](../../tests/test_icp_pipeline.py) (all passing via `unittest` / `pytest`): 30d milestone hold, 60d entry hold & right-censoring, 5–9 consecutive hold, MyStaff industry alignment guard, `<15` positives gate, Gower bounds/missing-safety/no-self-match, `_json_safe`, zero-day drop, day-30–60 dip exclusion, and ex-CS `NaN` size guard.
- **Key Artifacts / Outputs:**
  - `ICP_OUT/<as_of>_ICP_Analytics_Workbook.xlsx` (16 sheets, conditional-formatted KM summary).
  - `ICP_OUT/<as_of>_icp_dashboard_data.json` + 9-page offline HTML dashboard `ICP_OUT/html/<date>_ICP_Analytics_Dashboard.html` (verified via `cs-dashboard` `check_page.py`).
- **Source Links:**
  - [ICP/DOCUMENTATION.md](../../ICP/DOCUMENTATION.md), [ICP/config.py](../../ICP/config.py), [ICP/run_pipeline.py](../../ICP/run_pipeline.py), [ICP/ICP_Analytics.ipynb](../../ICP/ICP_Analytics.ipynb)
  - [step1_load.py](../../ICP/icp_pipeline/step1_load.py), [step2_enrich.py](../../ICP/icp_pipeline/step2_enrich.py), [step3_cohorts.py](../../ICP/icp_pipeline/step3_cohorts.py), [step4_profiles.py](../../ICP/icp_pipeline/step4_profiles.py), [step5_models_lookalikes.py](../../ICP/icp_pipeline/step5_models_lookalikes.py), [step6_outputs.py](../../ICP/icp_pipeline/step6_outputs.py)
  - [ICP/dashboard/README.md](../../ICP/dashboard/README.md), [dashboard_template.html](../../ICP/dashboard/dashboard_template.html), [tests/test_icp_pipeline.py](../../tests/test_icp_pipeline.py)

---

### 1.4 Early Signal Prediction (`client_growth_project/work/early_signal_prediction/`)

Strictly time-bounded day-90 predictive modeling to test whether early operational signals outperform day-90 headcount alone for forecasting client scaling.

- **Target / Outcome:**
  - **Target A (primary):** Eligible if `age_days >= 365` AND peak concurrent seats `< 5` throughout days `0–90` (`~(days_to_5 <= 90)`). Positive if `days_to_5 <= 365` (106 / 1,422 = **7.45%**).
  - **Target B:** Eligible if `age_days >= 730` AND `~(days_to_10 <= 90)`. Positive if `days_to_10 <= 730` (57 / 1,205 = **4.73%**).
  - **Target C:** Eligible if `age_days >= 730` AND `days_to_5 <= 365`. Positive if `seats_d730 > seats_d365` (68 / 178 = **38.20%**).
  - **Watch List:** Clients aged `90–364` days (249 clients; 227 scored).
- **Features / Inputs:**
  - Anchored to `data/client_profile.csv` (1,870 clients from 2020-01+, built by `prep.py` + `icp_prep.py` joining Monthly Billed Report role functions).
  - 13 numeric day-0–90 features (`seats_d30/60/90`, `starting_seats`, `starts_d90`, `starts_first_week`, `adds_d31_90`, `leavers_d90`, `peak_d90`, `days_to_2nd_start_capped`, `second_start_by_d90`, `functions_d90`, `function_known_d90`) + 3 categoricals (`region`, `initial_function`, `start_quarter`). Counts are `log1p`-transformed + standardized for linear models; `OneHotEncoder(min_frequency=20)`.
- **Algorithm / Library:**
  - 8-model comparison (`esp_models.py`): (1) Always-no base rate, (2) Single signal `seats_d90`, (3) L2 `LogisticRegression` (`class_weight="balanced"`, `C in {0.03, 0.1, 0.3, 1.0}`), (4) Elastic Net (`solver="saga"`, `l1_ratio in {0.3, 0.7}`), (5) `RandomForestClassifier` (300 trees, `balanced_subsample`), (6) `LGBMClassifier` (300 trees, `lr=0.03`, `num_leaves in {4,8}`, `scale_pos_weight`), (7) `XGBClassifier` (`max_depth in {2,3}`, `scale_pos_weight`), (8) Auto-best inner-PR-AUC family + `CalibratedClassifierCV(method="sigmoid")`.
  - Drivers & explainability: `shap` (`contributions()`) + unpenalized `statsmodels.Logit` (`odds_ratios()`).
- **Evaluation / QA Method:**
  - Strict expanding-window out-of-time backtest (Target A test years 2022–2025, `n=1,009`; Target B 2022–2024, `n=762`), inner time-ordered folds for hyperparameter tuning (average precision) & F1 threshold selection, tie-fair `top_hits()`, and 2,000-draw paired bootstrap vs both LR and `seats_d90`.
  - **Key verified findings (`RECONCILE.md`):**
    - Target A: LR pooled ROC AUC **0.8909**, PR AUC **0.4336**, Top-20% capture **77.8%** (beats `seats_d90` **0.8842** in 4/4 years, but paired bootstrap diff `+0.007 [-0.008, +0.024]` crosses zero; tree models do not beat LR). Simple rule (`>=2` staff at d90 OR 2nd start by d90) flags 34.6% and captures **90.3%** (65/72).
    - Target B: LR ROC AUC **0.9260** vs `seats_d90` **0.9318**.
    - Target C: 20×5-fold CV ROC AUC **0.526** — not predictable from day-90 signals.
    - Adjusted ORs (Target A): `seats_d90` **3.35** per seat, `second_start_by_d90` **3.09**; without headcount/start features, ROC AUC collapses to **0.557** (LR) / **0.587** (LGBM).
  - **Multi-role QA & critical leakage catch (`qa/`):** 8-gate Excel QA + 3-round reviewer + blind data-scientist & data-analyst cross-checks + automated `reconcile.py` (`MATCHED`). Round-1 review caught and removed `Category == "RTG"` (a current person-level status leaking outcome across all stints).
- **Key Artifacts / Outputs:**
  - `outputs/excel/<date>_Early_Signals_of_Account_Growth.xlsx` (10-tab `CSWorkbook`), PNG charts, model/watch-list CSVs, and 5 QA/reconciliation reports in `client_growth_project/qa/`.
- **Source Links:**
  - [plan.md](../../client_growth_project/work/early_signal_prediction/plan.md), [esp_data.py](../../client_growth_project/work/early_signal_prediction/esp_data.py), [esp_models.py](../../client_growth_project/work/early_signal_prediction/esp_models.py), [make_notebook.py](../../client_growth_project/work/early_signal_prediction/make_notebook.py), [build_early_signal_prediction.py](../../client_growth_project/work/early_signal_prediction/build_early_signal_prediction.py), [reconcile.py](../../client_growth_project/work/early_signal_prediction/reconcile.py), [early_signal_prediction.ipynb](../../client_growth_project/notebooks/early_signal_prediction.ipynb)
  - QA reports: [QA](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_QA.md), [REVIEW](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_REVIEW.md), [ANALYST](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_ANALYST.md), [STATS](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_STATS.md), [RECONCILE](../../client_growth_project/qa/2026-10-10_Early_Signals_of_Account_Growth_RECONCILE.md)

---

### 1.5 ICP Growth Potential (`client_growth_project/work/icp_growth_potential/`)

Regional (AMER vs APAC) high-growth account profiling across 2021–2026 cohorts.

- **Target / Outcome:** Four outcome groups (`1 Fast 5+ <=183d`, `2 Slow 5+`, `3 Not reached 5 active`, `4 Churned never 5`) plus binary `days_to5 <= 365` among clients aged `>=365d` with `seats_d90 < 5` *(older eligibility rule before ESP tightened to peak `<5` across days 0–90)*.
- **Features / Inputs:** SC Engagement List + MyStaff (OPTI mapped into APAC vs AMER via country→timezone→currency) + Monthly Billed Report (`icp_prep.py` 10-family regex `role_function()`). Predictive features (5): `seats_d90`, `adds_31_90.clip(upper=3)`, `functions_by_d90 >= 2`, `leavers_90 >= 1`, `brand == "OPTI"`.
- **Algorithm / Library:** Per-region unpenalized `statsmodels.Logit` + eligible-cohort descriptive rates (explicitly replaced Kaplan-Meier per `plan.md` so every Excel rate is a live formula).
- **Evaluation / QA Method:** Manual 5-fold CV ROC AUC (seed 42) per region + 8-gate `CSWorkbook` automated QA (G1–G8).
- **Key Artifacts / Outputs:** `outputs/excel/<date>_High_Growth_Account_Profile.xlsx` (14 tabs), CSVs, and charts.
- **Source Links:** [plan.md](../../client_growth_project/work/icp_growth_potential/plan.md), [icp_prep.py](../../client_growth_project/work/icp_growth_potential/icp_prep.py), [build_icp_growth_potential.py](../../client_growth_project/work/icp_growth_potential/build_icp_growth_potential.py), [icp_growth_potential.ipynb](../../client_growth_project/notebooks/icp_growth_potential.ipynb)

---

## 2. Survival, Churn, Growth & Disengagement Analysis

### 2.1 Controllable Seat Churn, Warning Signs & Churn Outlook (`Churn Analysis/churn_analysis_raw.ipynb`)

Master monthly-snapshot churn modeling pipeline linking 6 operational sources (Engagement Raw, PB-4108 full UB tickets via 5-step cascade, NCNS, Tardiness, Absences, Late Payments) to produce both an executive Warning Signs one-pager and an operational Churn Outlook dashboard.

- **Target / Outcome:**
  - *Continuous modeling target:* 3-month controllable seat-churn fraction `seat_churn_next_3m = min(1, seats_lost_next_3m / staff)` over `[t, t + 89]` (excludes record-only exits, replaced exits, and uncontrollable `exit_client_business_reasons`).
  - *Evaluated binary segments (24,795 client-months across 1,489 CS/OPTI clients, Apr 2024–Aug 2026):*
    1. `5+ staff` (`>=20%` seat churn, 5.6% base rate) — warning signs + models.
    2. `5+ staff, full exit` (drop to 0, 0.6% base rate, 18 clients) — warning signs only.
    3. `1–4 staff` (full exit to 0, 4.8% base rate) — warning signs + models.
- **Features / Inputs:**
  - 20 features (19 numeric + categorical `region`): 6 attendance (`ncns/tardiness/absence_index` normalized within `(month, size_band)` to `1.0 = average` to neutralize 2026 NCNS ~10× and Q3 2026 Tardiness ~3× automated-logging step changes, plus `any_*_3m`; post-Feb-2026 Absences masked as `NaN`), 3 payment (`late_payment_months/share/unresponsive_6m`), 2 staff (`resignations/cloudstaff_exits_per10_3m`), 3 profile (`headcount_change_6m`, `staff`, `client_age_years`), 5 early-warning (`service_dissatisfaction/business_reason_exits_per10_3m`, `client_risk_not_replaced_3m`, `client_notices_per10_1m`, `seat_churn_last_3m`), + `region`.
  - 16 discrete warning-sign indicators (`A1–A8`, `P1–P3`, `L1–L5`) and pairwise combinations (`MAX_PREVALENCE = 0.50`, `MIN_EVENT_MONTHS = 30`, `MIN_EVENT_CHURNED = 5`).
- **Algorithm / Library:**
  - **Three fractional-outcome models (Cell 74):**
    1. **Custom Fractional `Logit`:** Median fill + `__blank` indicator + signed-log (`sign(x)*log1p(|x|)`) + z-score + one-hot `region`; fits `sklearn.linear_model.LogisticRegression(C=1.0)` on doubled rows `(Z, 1)` weight `y` and `(Z, 0)` weight `1 - y`.
    2. **`LGBMRegressor`** (`objective="cross_entropy"`, 400 trees, `lr=0.03`, `num_leaves=15`, `min_child_samples=40`, `reg_lambda=1.0`).
    3. **`XGBRegressor`** (`objective="reg:logistic"`, 400 trees, `lr=0.03`, `max_depth=4`, `tree_method="hist"`, `enable_categorical=True`).
  - **Exact Percentage-Point Attribution (`to_points` + `explain_model`):** Maps TreeSHAP (`shap.TreeExplainer` for LGBM, native `pred_contribs=True` for XGB) and linear log-odds onto probability scale via exact secant scaling `(p - p0) / sum(raw)`, guaranteeing `sum(contrib) == p - p0` (`atol=1e-4`).
  - **Warning-sign & synergy inference:** Whole-client cluster bootstrap (300–500 draws via `np.bincount`) for 95% CIs on relative risk (`churn_with / churn_without`) and pair synergy (`churn_both / max(churn_only1, churn_only2)`). Signed-log PCA diagnostic verifies feature redundancy without sacrificing interpretability.
- **Evaluation / QA Method:**
  - Out-of-time split: train `<= 2025-10-01`, test `2026-01-01..2026-08-01`:
    - `5+ staff`: Logistic **0.71**, XGBoost **0.68**, LightGBM **0.63** (top 10% captures 26% of churners).
    - `1–4 staff`: Logistic **0.69**, LightGBM **0.67**, XGBoost **0.60** (top 10% captures 27–29%).
  - 5-fold new-client OOT check confirms minimal drop on unseen clients. Monthly rolling backtest (`BACKTEST_FROM = "2025-04-01"`) benchmarks portfolio seat-loss forecasts (~9% low bias → treated as floor) and retention capacity curves.
  - Pre-build JSON verifiers ([verify_onepager.py](../../Churn%20Analysis/work/churn_warning_signs/verify_onepager.py), [verify_outlook.py](../../Churn%20Analysis/work/churn_outlook/verify_outlook.py)) check SHAP additivity (`<5e-4`), monotone gains/capacity curves, dictionary traceability, salted-hash `C-[0-9A-F]{6}` anonymisation, and zero `"Shortcode":` leaks.
- **Key Artifacts / Outputs:**
  - Local `Desktop/Projects/Churn Analysis/Dashboards/<date>_{Churn_Warning_Signs,Churn_Outlook,Churn_Outlook_with_shortcodes}.html` + backing JSONs & local-only salt/shortcode CSV keys.
  - Exploratory reconciliation report: [Churn Analysis/reference code/02_churn_eda.html](../../Churn%20Analysis/reference%20code/02_churn_eda.html) (pull-outs `>=5 seats & >=30%` unreplaced in 1m; workbook XLOOKUP audit).
- **Source Links:**
  - [churn_analysis_raw.ipynb](../../Churn%20Analysis/churn_analysis_raw.ipynb), [churn_analysis_readout.md](../../Churn%20Analysis/churn_analysis_readout.md), [churn_warning_signs_guide.md](../../Churn%20Analysis/churn_warning_signs_guide.md)
  - [build_dashboards.py](../../Churn%20Analysis/work/build_dashboards.py), [churn_outlook/README.md](../../Churn%20Analysis/work/churn_outlook/README.md), [churn_warning_signs/README.md](../../Churn%20Analysis/work/churn_warning_signs/README.md)

---

### 2.2 Stable-Seat Churn (`Churn Analysis/stable_seat_churn.ipynb`)

Three-part study quantifying confirmed churn-out risk for accounts sitting at flat headcount for 3 consecutive months, identifying the seat-count dividing line, and testing 1-seat role effects.

- **Target / Outcome:** Confirmed full churn-out (`exit`: drop to `0` seats held for `EXIT_CONFIRM_MONTHS = 3` consecutive month-ends; shorter drops flagged `dip`) at `9, 12, 15, 18` months after a 3-month flat-headcount anchor (`STABLE_MONTHS = 3`, `ANCHOR_FROM = 2018-01`). Part 3B tracks start-at-1 cohorts (`>=2016-01`, held exactly 1 seat for first 6 month-ends) out to 48 months.
- **Features / Inputs:** Cleaned SC Engagement List (`month-end` active boundary `end >= month_end`) + Staff Report with Details (`JP Title Base (Filled)`, `JP Category (Filled)` via `jp_titles.backfill_jp`, conditioned on `role_match` to prevent Staff Report current-snapshot leakage).
- **Algorithm / Library:** Youden's J optimal seat dividing line, Mann-Whitney U tests, single-feature AUCs across overlapping size cohorts (`<5, 5+, 10+, 15+, 20+`), and `statsmodels.formula.api.logit` likelihood-ratio test (`y ~ C(role_match) + C(anchor_year)` vs `+ C(cat_group)`).
- **Evaluation / QA Method:** 400-draw client-cluster bootstrap for AUC 95% CIs; stability robustness check (`max - min <= 1` over 3 month-ends); LRT proves 1-seat JP category adds no significant churn signal once `role_match` and `anchor_year` are controlled (`p = 0.47`, AUC `0.794 → 0.799`).
- **Key Artifacts / Outputs:** Local `Desktop/Projects/Churn Analysis/Outputs/stable_seat_clients_<date>.csv` (1,995 clients).
- **Source Links:** [Churn Analysis/stable_seat_churn.ipynb](../../Churn%20Analysis/stable_seat_churn.ipynb)

---

### 2.3 1–2 Seat to 5+ & 1-to-2 Growth Analysis (`Churn Analysis/client_growth_5plus.ipynb`)

Three-part longitudinal study of small-account scaling (from `1–2` seats to `5+` and from `1` seat to sustained `2+`).

- **Target / Outcome:**
  - *Part 1:* Monthly snapshots (`>=2018-01`) at `1–2` seats with `peak_so_far < 5` reaching `>=5` seats within 36 months (or 24 months for 2023+ operational sources).
  - *Part 2:* 1-seat snapshots (`ever2 < 2`) reaching **sustained `2+` seats** (two consecutive month-ends, filtering single-month handover spikes) within 12 months.
  - *Part 3:* Starting seat-size distribution after 1-month ramp-up (`2016-01..2026-09`).
- **Features / Inputs:** SC Engagement List, MyStaff (noting current-snapshot survivorship caveat: only 26% historical match), Staff Report (`jp_titles.backfill_jp`), plus 2023+ operational sources (PB-4108, Attendance, Late Payments, Client NPS) and person-in-seat tenure/replacement features (`±62d` replacement window).
- **Algorithm / Library:** Vectorized Poisson(1) Bayesian client bootstrap (300 draws) for single-signal relative risk, `LogisticRegression(C=0.5, class_weight="balanced")`, `LGBMClassifier(num_leaves=15, min_child_samples=60)`, `shap`, and discrete-time hazard curves.
- **Evaluation / QA Method:** 5-fold `GroupKFold(groups=client)` + out-of-time split (`<=2021` train vs `2022–2023` test): **AUC 0.73** on both for `1–2 -> 5+` (top decile LGBM grows at 21%, `1.9x` typical); `GroupKFold` **AUC 0.62** for `1 -> 2`.
- **Key Artifacts / Outputs:** Notebook diagnostic tables, hazard curves, SHAP summaries.
- **Source Links:** [Churn Analysis/client_growth_5plus.ipynb](../../Churn%20Analysis/client_growth_5plus.ipynb)

---

### 2.4 Engagement EDA & `lifelines` Survival Modeling (`Disengagement/` & `Churn Analysis/reference code/`)

*(Note: [Disengagement/SC_disengagement.ipynb](../../Disengagement/SC_disengagement.ipynb) and [Disengagement/SC_engagement_EDA.ipynb](../../Disengagement/SC_engagement_EDA.ipynb) are byte-for-byte identical to the copies in `Churn Analysis/reference code/`.)*

- **Target / Outcome:**
  - *EDA (`SC_engagement_EDA.ipynb`):* Engagement profiling, M:N key cardinality, overlap/gap checks, and 9 boolean DQ flags.
  - *Survival (`SC_disengagement.ipynb` Cells 8–9):* Time to held `5+` seats (`>=30d` hold, excluding launched-at-5+ within 14d), account retention (`>30d` zero-HC gap = churn vs `<=30d` backfill), and **Day-30 / Day-180 landmark retention** (clock restarted at landmark to prevent immortal-time bias).
  - *Predictive (`SC_disengagement.ipynb` Cell 18):* Active small-starter accounts (`launch_size in [1,2]`, currently `<10` seats) reaching & holding `10+` seats within 365 days across multi-age snapshots (`[30, 90, 180, ..., 3600]`).
- **Features / Inputs:** SC Engagement List + MyStaff + `Seats Churn (OPERATIONAL)` workbook (1:1 5-key left join for UBER exit reasons). Snapshot features: backward `merge_asof` `hc_now`, 90-day `growth_recent`/`hires_recent`/`exits_recent`, `log_age`, `launch_size`, `Region`, `Industry Roll Up`. *(Gotcha: Cell 15 is a stale duplicate of Cell 4 that clobbers outputs if Run All is used; Cell 1 also skips `SC_engagement_EDA.ipynb`'s internal-account filter.)*
- **Algorithm / Library:**
  - `lifelines.KaplanMeierFitter` + `lifelines.statistics.multivariate_logrank_test` + `kmf.confidence_interval_survival_function_.asof(t)` (masking `<20` at-risk cells).
  - Three-way predictive benchmark: `LogisticRegression(max_iter=2000)` (odds ratios), `HistGradientBoostingClassifier(max_depth=3, lr=0.05, early_stopping=True)` (`permutation_importance`), and `lifelines.CoxPHFitter(penalizer=0.05)` (`CoxModel` returning `1 - S(H)`).
- **Evaluation / QA Method:** Leak-free temporal split (`test_start = today - (H + HOLD + TEST_DAYS)`; Cox censored at `test_start - HOLD`), ROC AUC, Average Precision, Brier score, top-10% lift, decile calibration, train-vs-test drift check, and cross-model top-10% agreement matrix.
- **Key Artifacts / Outputs:** Styled KM industry CI tables, landmark survival plots, active-account `High`/`Medium`/`Low` potential tiers, clipboard exports.
- **Source Links:**
  - [Disengagement/SC_engagement_EDA.ipynb](../../Disengagement/SC_engagement_EDA.ipynb), [SC_disengagement.ipynb](../../Disengagement/SC_disengagement.ipynb), [data_dictionary.md](../../Disengagement/data_dictionary.md), [business_rules.md](../../Disengagement/business_rules.md)
  - Identical copies: [Churn Analysis/reference code/SC_engagement_EDA.ipynb](../../Churn%20Analysis/reference%20code/SC_engagement_EDA.ipynb), [SC_disengagement.ipynb](../../Churn%20Analysis/reference%20code/SC_disengagement.ipynb)

---

## 3. NLP, Embeddings, Topic Modeling & LLM Pipelines

### 3.1 News Event Classification, Identity Disambiguation, Role Matching & Segment Relevance (`src/cloudstaff_dev/` & `News Scraper/`)

CPU-only hybrid rules + NLP/embedding architecture powering company signal extraction, role matching, and segment-level market tailwinds.

- **Target / Outcome:**
  - *Company identity (`signals/identity.py`):* Binary `about_company` decision separating true coverage from passing mentions/homonyms (`company_summary.csv` vs `review.csv`).
  - *Event classification (`signals/news/classify.py`, `nlp.py`):* 9 categories (`PE buyout`, `Funding round`, `Restructuring` → post-split `Layoffs`, `M&A`, `Leadership change`, `Expansion / new office`, `Contract / partnership win`, `Product launch`, `Other / Unclassified`) + confidence tier (`high`, `medium`, `low`).
  - *Role matching (`common/roles.py`):* 4 verdicts (`on-site`, `we fill`, `possible`, `no match`) mapping posted careers-page job titles onto Staff Central JP title bases.
  - *Segment relevance & tailwind (`signals/segments/`):* Binary industry (`>=3` pts) × region (`>=2` pts) inclusion, 9 theme weights (`+1.0` to `-0.3`), and shrunk `industry_trend` in `[0, 1]`.
- **Features / Inputs:** RSS/newsroom headlines + full extracted article text (`signals/reader/`), 30-day website identity cards (`profile.py`), company metadata (`aliases`, `context`, `ticker`, `employees`), Staff Central `Staff Report with Details*.xlsx`, curated `segment_sources.csv` (81 rows), and synthetic headline templates (`event_examples.py`).
- **Algorithm / Library:**
  - **Regex + veto rules (`classify.py`):** First-match `RULES` guarded by category-specific `NOT` false-positive regexes, `PROFILE` SEO dropper, and post-hoc `split_layoffs()`.
  - **spaCy (`en_core_web_sm`):** NER spans (`entities`) and dependency-parsed actor/object/amount/certainty extraction (`events`, `denied` resets to `Other`).
  - **Sentence Embeddings (`sentence-transformers/all-MiniLM-L6-v2`, 384-d float32):** Article-to-company semantic fit (`FIT_LOW = 0.05`), greedy multi-outlet story deduplication (`STORY_SIM = 0.72` within 10d), and `RoleMatcher` (`ONSITE` regex first, then cosine `>= 0.80` = `we fill`, `0.62–0.80` = `possible`).
  - **Zero-Shot NLI (`MoritzLaurer/deberta-v3-xsmall-zeroshot-v1.1-all-33`):** Multi-label company (10 labels) and segment (9 labels) NLI (`>=0.75` + company in headline upgrades `Other`).
  - **Headline Event Classifier (`EventClassifier`):** `sentence-transformers/all-mpnet-base-v2` + `LogisticRegression(max_iter=3000, C=10)` auto-trained on 4× instantiations of `event_examples.py` (company name masked to `"Acme"`), combined with regex rules via `combine_event()` (`EVENT_VETO = 0.8`, `EVENT_ADD = 0.75` excl. Expansion, `EVENT_OVERRIDE = 0.9`).
  - **Optional Trained Models (`nlp train`):** Balanced `LogisticRegression` on 11 `identity.FEATURE_NAMES` (`about_company.pkl`, active at `>=0.7`/`<=0.3`), plus `SetFitModel` on `all-MiniLM-L6-v2` (`setfit_category/`, requires `>=8` examples/class).
  - **Segment Tailwind (`segment.py`):** Recency-weighted `tailwind_index` with Bayesian shrinkage `industry_trend = clamp(0.5 + 0.5 * tailwind_index * n / (n + 10), 0, 1)`.
- **Evaluation / QA Method:**
  - **Event harness ([eval_events.py](../../News%20Scraper/eval/eval_events.py)) on [gold_events.csv](../../News%20Scraper/eval/gold_events.csv) (865 rows: 672 build / 193 holdout):** Holdout precision/recall improved from **0.60 / 0.47** (rules alone) to **0.66 / 0.55** (rules + MPNet; `high` tier 16/18 ≈ **89%**). *(Note: `gold_events.csv` has 0 rows for `Contract / partnership win` and `Product launch`.)*
  - **Identity harness ([eval_identity.py](../../News%20Scraper/eval/eval_identity.py)) on [gold_identity.csv](../../News%20Scraper/eval/gold_identity.csv) (177 rows, 28 companies):** Target `>=0.90` precision; achieved **95.4% P / 100% R** on 10 sample companies, **93%** on 177-article Claude sample, and **42/42** on 100-company Priority List stress test.
  - **Blind & synthetic testsets:** `python -m cloudstaff_dev.signals testset gather|sheet|score` ([testset.py](../../src/cloudstaff_dev/signals/news/testset.py)) across 9 search buckets, plus 1,210-headline adversarial benchmark ([synthetic_headlines.xlsx](../../News%20Scraper/eval/synthetic_headlines.xlsx), [prompt.txt](../../News%20Scraper/eval/prompt.txt)).
  - **Unit tests:** 28 identity tests in [tests/signals/test_identity.py](../../tests/signals/test_identity.py) + 4 layoff/check-sheet tests in [tests/signals/test_check_sheet.py](../../tests/signals/test_check_sheet.py).
- **Key Artifacts / Outputs:** SQLite `nlp_articles` & `nlp_event_probs` in `news.db`; cached `MODELS/event_clf_<hash>.pkl`, `about_company.pkl`, `setfit_category/`; `<collected>/{company_summary,signal_events,review}.csv`; `SEGMENTS_OUT/industry_trend.csv`.
- **Source Links:**
  - [nlp.py](../../src/cloudstaff_dev/signals/news/nlp.py), [classify.py](../../src/cloudstaff_dev/signals/news/classify.py), [event_examples.py](../../src/cloudstaff_dev/signals/news/event_examples.py), [testset.py](../../src/cloudstaff_dev/signals/news/testset.py), [identity.py](../../src/cloudstaff_dev/signals/identity.py), [common/roles.py](../../src/cloudstaff_dev/common/roles.py)
  - [segments/relevance.py](../../src/cloudstaff_dev/signals/segments/relevance.py), [segments/sectors.py](../../src/cloudstaff_dev/signals/segments/sectors.py), [segments/segment.py](../../src/cloudstaff_dev/signals/segments/segment.py)
  - [News Scraper/README.md](../../News%20Scraper/README.md), [eval_events.py](../../News%20Scraper/eval/eval_events.py), [eval_identity.py](../../News%20Scraper/eval/eval_identity.py), [gold_events.csv](../../News%20Scraper/eval/gold_events.csv), [gold_identity.csv](../../News%20Scraper/eval/gold_identity.csv), [prompt.txt](../../News%20Scraper/eval/prompt.txt), [synthetic_headlines.xlsx](../../News%20Scraper/eval/synthetic_headlines.xlsx)

---

### 3.2 UB Disengagement Reason Categorization (`reference_code/UB Reason categorizing/`)

End-to-end 12-phase (Phases 0–11) embedding, topic-clustering, and human-gated LLM taxonomy discovery & classification pipeline for historical UB4108 disengagement notes (`<= 2024-03-31`, 7,860 tickets / 2,101 unique cleaned notes).

- **Target / Outcome:** 3-level disengagement taxonomy per ticket — **Level 1** (`main_cat`: 5 groups — `Resignation`, `Service Dissatisfaction`, `Business Reason`, `For Record`, `Other/Unknown`), **Level 2** (`sub_cat`: 18 approved categories in `v1-c29284b4`), and **Level 3** (`detail_cat`: granular snake_case leaf) — plus backfilled structured form columns (`Vol/Inv_backfilled`, `UB Type_backfill`).
- **Features / Inputs:** `PB4108 Disengagement 2020 onwards.xlsx` (sheet `PB 4108`): primary free-text `Reason for Disengagement:` (with colon), plus 15 structured `Type of *` form-tree columns and comment columns used strictly for deterministic Step 7b fallback when the free-text note is `FORM_DIRECTION_ONLY`, `BLANK`, or `UNKNOWN`.
- **Algorithm / Library:**
  - **Embeddings (Phase 3):** `sentence-transformers/all-MiniLM-L6-v2` (`batch_size=64`, L2-normalized), incrementally cached in `.npz` keyed by `sha1(note_clean)[:16]`.
  - **Topic Clustering (Phase 4):** `BERTopic` (`embedding_model=None`) + `UMAP(n_neighbors=15, n_components=5, min_dist=0.0, metric="cosine", random_state=42)` + `HDBSCAN(min_samples=5, metric="euclidean", cluster_selection_method="eom")` + `CountVectorizer(ngram_range=(1,3), min_df=2)`. Sweeps `min_cluster_size in [10, 20, 30, 50]` on coherence & cosine silhouette; selects `10` (69 clusters + outliers).
  - **Cluster Cards & Outlier Mini-Themes (Phase 5):** Maximal Marginal Relevance (`mmr_pick`, `lam=0.6`) with `0.02 * log1p(records)` volume bonus selects 8 diverse examples/cluster; `AgglomerativeClustering(metric="cosine", linkage="average", distance_threshold=0.35)` groups HDBSCAN `-1` outliers into mini-themes (`O00..O46`, `>=3` unique notes or `>=5` tickets).
  - **Multi-Stage LLM File-Exchange + Human Gate (Phases 6–7):**
    - `6a` Discovery (116 cards → `DISCOVERY_SCHEMA`) → `6b` Consolidation (`CONSOLIDATION_SCHEMA`) → `6c–6d` human review Excel (`taxonomy_review_v1.xlsx`) compiling content-hashed `taxonomy_approved_v1.json`.
    - `7a` Batched per-note classification (40,000-char batches, JSONL cache keyed by note + taxonomy hash + model + prompt version) → `7b` deterministic form-tree walker + `TEST_RE`/`CANCEL_RE` overrides + automated `review_required` flags (`confidence < 0.75` or `UNKNOWN` mismatch).
- **Evaluation / QA Method:**
  - Standalone JSON validator `reference_code/UB Reason categorizing/artifacts/llm/classification/validate_response.py` *(gitignored local helper)* checks required keys, zero missing/duplicate/unknown `note_key`s, taxonomy membership, no primary-in-secondary overlap, `UNKNOWN` consistency, confidence `[0, 1]`, and field types.
  - Three-layer human accuracy audit: stratified sample (499 notes: **87.8%** exact, **91.4%** reviewer rules, **95%** main category), blind note spot-check (100 notes: **92%** exact, **100%** main category), blind form-derived spot-check (50 tickets: **95%** main category, **52%** exact sub / **81%** general Business Reason), plus combined 1,339-row `gold_labels.{xlsx,csv}`.
  - Phase 10 Windows Excel COM values-only writer runs cell-by-cell verification against raw source before atomic save.
- **Key Artifacts / Outputs:** Local gitignored `outputs/ub_reason_classification.xlsx` (10 sheets), validation/gold workbooks, `taxonomy/taxonomy_approved_v1.json`, plus `<input> - categorized.xlsx` and `<input> - backfill to 2024-03.xlsx` in OneDrive.
- **Source Links:**
  - [ub_reason_categorization.ipynb](../../reference_code/UB%20Reason%20categorizing/ub_reason_categorization.ipynb)
  - Local gitignored LLM helpers (excluded by `UB Reason categorizing/.gitignore`): `artifacts/llm/classification/validate_response.py`, `artifacts/llm/write_discovery.py`, `artifacts/llm/write_consolidation.py`

---

### 3.3 Competitor Client Extraction & Local Ollama/Qwen LLM Triage (`Client Extraction (CS Jobs)/`)

Hybrid deterministic parser + local-only LLM suggestion pipeline extracting `(competitor BPO -> overseas client)` pairs from candidate resumes without sending PII to external cloud APIs.

- **Target / Outcome:** Confirmed/pending `(client_name, name_key, competitor)` mappings (`competitor_clients.csv`) feeding `prior_bpo_flag` (17 pts in EMEA Lead Grading; 10 pts in Account Priority New Logo).
- **Features / Inputs:** `candidate_tracker_report_extract.xlsx` (18,302 rows, 3,640 unique `Company` texts + `Work History Campaign`), 41-competitor regex dictionary, and persistent human review sheets (`client_terms_review.xlsx`, `Needs Review`).
- **Algorithm / Library:**
  - **Rule parser (`competitor_client_extraction.ipynb`):** Trap flagging (`REVIEW_PATTERNS`) → region/descriptor stripping → 41-competitor matching + legal/city suffix consumption → separator splitting & connector/geo peeling → `difflib.SequenceMatcher` canonicalisation (`ratio > 0.9` or `>=6`-char shared prefix) → persistent `TERMS_FILE` & fuzzy-ignore (`0.88`).
  - **Local LLM helper (`qwen_client.py` + `review_suggestions.py`):** Zero-dependency stdlib (`urllib.request`) Ollama `/api/chat` client targeting `qwen3.5:4b` (`num_ctx=4096`, `temperature=0`, `seed=7`, `think=False` with auto-fallback, SHA-256 JSONL cache, exponential backoff) constrained by strict JSON Schema (`competitor`, `clients`, `confidence`, `reason`). Appends 4 `LLM *` suggestion columns to `Needs Review` for human sign-off.
- **Evaluation / QA Method:** Unfed holdout `accuracy_check.xlsx` (40 `client found` + 10 `no client` unchecked texts, re-scored overall, by status, by checker, and row-weighted; strictly never fed back into extraction). *(Note: `review_suggestions.py` tested against mock Ollama server pending local Ollama install.)*
- **Key Artifacts / Outputs:** `DATA_DIR/client_extraction_output.xlsx` (6 tabs), `client_extraction_llm_suggestions.xlsx`, `qwen_cache.jsonl`, and zero-PII handoff `COMPETITOR_MAP` (`competitor_clients.csv`).
- **Source Links:** [CLAUDE.md](../../Client%20Extraction%20%28CS%20Jobs%29/CLAUDE.md), [competitor_client_extraction.ipynb](../../Client%20Extraction%20%28CS%20Jobs%29/competitor_client_extraction.ipynb), [qwen_client.py](../../Client%20Extraction%20%28CS%20Jobs%29/qwen_client.py), [review_suggestions.py](../../Client%20Extraction%20%28CS%20Jobs%29/review_suggestions.py), [export_client_map.py](../../Client%20Extraction%20%28CS%20Jobs%29/export_client_map.py)

---

## 4. Rule-Based Scoring, Statistical Helpers & Adhoc Analyses

### 4.1 Account Priority, Lead Grading, People-in-News & UK Market Trends (`src/cloudstaff_dev/{scoring,leads}/`)

- **Target / Outcome:**
  - *Account Priority (`scoring/priority.py`, profile `dashboard_v3`):* 0–100 `priority_score`, within-goal percentile tiers (`Tier 1` top 10%, `Tier 2` next 30%, `Tier 3` remainder), stacked `act_now_bonus`, and team routing (`BDM`/`SDR`/`Marketing`).
  - *Lead Grading (`leads/grade.py`, `rules.py`, `events.py`):* Pre-HubSpot 0–100 score + per-list percentile tiers with mandatory **Tier-3 no-signal floor** (Fit alone cannot lift into Tier 1/2) and pre-scoring gates (`Excluded: distressed`, `Existing client`, `Duplicate`).
  - *UK Market Trends (`leads/industry_trends.py`):* Quarterly UK corporate consolidation/takeover series (`2018Q1+`) and 1/3/6/12m operating-company net growth by industry group.
  - *People-in-News (`leads/people_news.py`):* Heuristic `worth`-ranked contact/director news mentions, quotes, and 6 Cloudstaff themes.
- **Features / Inputs:**
  - *Account Priority:* Website visits/forms/Team Builder (30), News & Hiring (30), Fit from Client Propensity (20 NL / 25 OG), Diamond referral (10 NL), Competitor client (10 NL), 6m gross seat adds (15 OG), Industry trend modifier (`0.9 + 0.2 * trend`).
  - *Lead Grading:* Weights redistributed to News & Hiring (50: 25 news + 25 JP-matched `roles_we_fill`), Fit (33), Competitor client (17); noisy-OR 30-day event compounding (`1 - prod(1 - v_i)`) across news, parent news (`0.5×`), CQC M&A/expansion, and Find a Tender contracts.
  - *UK Market Trends:* Companies House `BasicCompanyData` bulk zips + PSC daily snapshot (`>=50%` or board-control corporate owners) + official CH quarterly stats `.xlsx` + UK SIC 2007 crosswalk (`uk_sic_to_industry_group.csv`).
- **Algorithm / Library:** Pure Python/pandas deterministic formulas with Excel half-away-from-zero `xl_round()`, dynamic `known_mean_fill()` per goal, family-decayed Act Now bonus stacking (`stack_decay = 0.5`), and PSC directed ownership graph traversal (`ownership.py` / `industry_trends.py`).
- **Evaluation / QA Method:**
  - Golden Test 1 (400-row [fixtures/accounts.csv](../../Marketing%20Intelligence/account_priority/fixtures/accounts.csv), 15 cols, 0 mismatches) and Golden Test 2 (800-row [fixtures/account_priority_dashboard.json](../../Marketing%20Intelligence/account_priority/fixtures/account_priority_dashboard.json), 10 cols, 0 mismatches) inside [format_priority_data.ipynb](../../Marketing%20Intelligence/account_priority/format_priority_data.ipynb).
  - Pipeline DQ gates + 4 config tests ([tests/leads/test_config.py](../../tests/leads/test_config.py)) + official CH register net-change reconciliation assertions in `industry_trends.py`.
- **Key Artifacts / Outputs:** `ACCOUNT_PRIORITY_OUT/priority_company_info_combined*.xlsx` + JSON/HTML dashboard; `lead_grades_<list>.{xlsx,json}` + HTML dashboard; `INDUSTRY_TRENDS_OUT/industry_trends.json`; `people_in_news_<list>_<date>.xlsx`.
- **Source Links:**
  - [scoring/priority.py](../../src/cloudstaff_dev/scoring/priority.py), [leads/rules.py](../../src/cloudstaff_dev/leads/rules.py), [leads/grade.py](../../src/cloudstaff_dev/leads/grade.py), [leads/events.py](../../src/cloudstaff_dev/leads/events.py), [leads/industry_trends.py](../../src/cloudstaff_dev/leads/industry_trends.py), [leads/people_news.py](../../src/cloudstaff_dev/leads/people_news.py)
  - [BUSINESS_RULES.md](../../Marketing%20Intelligence/account_priority/BUSINESS_RULES.md), [FIT_CARD_GUIDE.md](../../Marketing%20Intelligence/account_priority/FIT_CARD_GUIDE.md), [lead_grading/README.md](../../Marketing%20Intelligence/lead_grading/README.md)

---

### 4.2 Statistical & Lean Six Sigma Helpers (`client_growth_project/`)

- **Target / Outcome:** Reusable inferential statistics, process capability, and live browser-side hypothesis testing for dashboards and Excel workbooks.
- **Features / Inputs:** Tabular pandas Series / contingency tables / dashboard filter slices.
- **Algorithm / Library:**
  - Python ([stats_helpers.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py)): `scipy.stats` + `numpy` implementations of `wilson_ci` (plus Excel-2007 `WILSON_LO/HI` formula templates), `two_proportion_test`, `chi_square`, `compare_means` (Welch t + Mann-Whitney U), `linear_trend`, `imr_limits` (±2.66 MRbar + Western Electric run-of-8), `capability` (`Cp`/`Cpk`), `dpmo_sigma`, `pareto`, and `min_sample_for_proportion`.
  - Pure-JS engine ([dashboard_template.html](../../client_growth_project/work/client_growth_dashboard/dashboard_template.html)): Lanczos `lnGamma`, regularized incomplete gamma `gammaQ`, tie-corrected `kruskal`, `chi2Contingency` (Yates `df==1`), `chi2GoF`, `wilson`.
- **Evaluation / QA Method:** [verify_stats.py](../../client_growth_project/work/client_growth_dashboard/verify_stats.py) extracts `<script id="core">` from built HTML, runs headless Chrome across 6 filter combinations, and asserts parity against `scipy.stats` (`tol = 1e-6`, observed max diff `1.3e-12`).
- **Key Artifacts / Outputs:** Embedded into `Client_Growth_Dashboard.html` and `CSWorkbook` Excel deliverables.
- **Source Links:** [stats_helpers.py](../../client_growth_project/.claude/skills/cs-data-analytics/scripts/stats_helpers.py), [verify_stats.py](../../client_growth_project/work/client_growth_dashboard/verify_stats.py), [qa_full.py](../../client_growth_project/work/client_growth_dashboard/qa_full.py)

---

### 4.3 Adhoc APAC Role Ranking (`Adhoc/Top roles APAC/`)

- **Target / Outcome:** Top JP Titles (`TOP_N = 15`), JP Categories (`10`), per-vertical top-5 roles, and per-client role shares for APAC verticals engaged in the last 12 months (`Engagement Date >= 2025-11-01`).
- **Features / Inputs:** SC Engagement List + MyStaff (`Custom_Division (Hubspot)` filtered to `APAC_VERTICALS`: `AUFS, AUHE, AURE, AUBC, APAC, AURW, AUMS`) + Staff Report with Details.
- **Algorithm / Library:** Contract-validated loading + inline pre-migration `strip_title()` and strict conflict-blocking `backfill_jp()` (now canonically in [src/cloudstaff_dev/common/jp_titles.py](../../src/cloudstaff_dev/common/jp_titles.py)), computing shares over mapped rows only and flagging `n < 30` small-sample verticals.
- **Evaluation / QA Method:** Contract validation (`validate_contract()`), unmapped-share reporting, and conflict/unfilled audit tables from `backfill_jp()`. *(Note: `code_arch.ipynb` in the same folder is a static reference copy of Account Priority v0.4.)*
- **Key Artifacts / Outputs:** 4 matplotlib charts and clipboard summary tables.
- **Source Links:** [top_roles_APAC.ipynb](../../Adhoc/Top%20roles%20APAC/top_roles_APAC.ipynb), [code_arch.ipynb](../../Adhoc/Top%20roles%20APAC/code_arch.ipynb)

---

### 4.4 Archived Scoring Experiments & DOM Parity Harness (`Marketing Intelligence/archive/`)

- **Target / Outcome:** Historical mock-phase scoring benchmarks (400-row Excel workbook `SCORING_WORKBOOK` and 800-row `cs-dashboard` v1 prototype with Act Now bonuses and round 40/40/10/10 & 40/40/20 weights).
- **Features / Inputs:** Seeded synthetic accounts (`seed 42` & `seed 2026`), mock roles (`seed 11`), mock 6m seat adds (`seed 7`), and [score_adjustments.json](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/score_adjustments.json).
- **Algorithm / Library:** Live Excel formula generation (`openpyxl` in `generate_mock_workbook.py`), Python parity rescoring (`prep.py`), and headless Chrome/Edge DOM-vs-pandas verification (`verify.py` across 9 filter states).
- **Evaluation / QA Method:** Exact workbook formula reproduction check in `prep.py` + end-to-end rendered KPI/histogram/table-order assertion in `verify.py` (`OVERALL: PASS`).
- **Key Artifacts / Outputs:** Archived fixtures preserved in `Marketing Intelligence/account_priority/fixtures/` for active golden tests.
- **Source Links:** [generate_mock_workbook.py](../../Marketing%20Intelligence/archive/reference%20materials/scripts/generate_mock_workbook.py), [make_mock_data.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/make_mock_data.py), [prep.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/prep.py), [verify.py](../../Marketing%20Intelligence/archive/work/account_priority_dashboard/verify.py)

---

### 4.5 Client-Specific Inventory Replenishment & 3PL Allocation (`Lickimat/`)

- **Target / Outcome:** Per-SKU Amazon FBA recommended replenishment quantity, priority status (7 ranks), 8 exception flags, weekly GBP profit priority (`pw_gbp`), and (next phase) 3PL warehouse-constrained `can_send` quantities.
- **Features / Inputs:** `INVENTORY_RECOMMENDATION2.xlsx` (UK/US/AU Amazon FBA snapshots + VA reco logs), `LICKIMAT TABLE .xlsx` (UK/US/AU/DE net revenue/margin/units), plus next-phase `warehouse_stock.csv` & `other_demand.csv`.
- **Algorithm / Library:**
  - 3-branch deterministic replenishment model ([rules.py](../../Lickimat/rules.py)): `weekly_demand = s30 / (30/7)` (stockout-adjusted to `max(s30_wk, s90_wk)` when `avail <= 0`); Branch A (`s90=0, s30=0` → keep-alive `ceil(2 - stock)`), Branch B (`dem < 1/wk` → top-up to 10 if `<5`), Branch C (`dem >= 1/wk` → `ceil(8 * dem - stock)` for 4w lead + 4w buffer, `>26w` excess).
  - Next-phase C1–C4 + 3PL allocation ([mock_warehouse.py](../../Lickimat/mock_warehouse.py)): adds `fc-transfer` & `Reserved FC Processing`, 90d historical OOS trigger, `price <= 0` keep-alive skip, slow-seller cap, variant-aware `item_of()`, and greedy shared-item allocation of `free_stock = max(0, on_hand - other_demand)` in priority order.
- **Evaluation / QA Method:** Independent raw-to-output reconciler [Lickimat/verify.py](../../Lickimat/verify.py) (re-reads Excel without importing `prep.py`/`rules.py`, verifies row/unit/VA totals, R1 `<4w cover => reco > 0`, and FX/profit math) + seeded synthetic test harness (`SEED = 20261125`, scenarios S0–S9) with 4 hard allocation invariants.
- **Key Artifacts / Outputs:** `lickimat_replenishment.json`, offline HTML dashboard, 12 handoff CSVs, and 4 mock warehouse test CSVs (all under `~/Desktop/Projects/Client/Lickimat/`).
- **Source Links:** [Lickimat/rules.py](../../Lickimat/rules.py), [Lickimat/prep.py](../../Lickimat/prep.py), [Lickimat/verify.py](../../Lickimat/verify.py), [Lickimat/mock_warehouse.py](../../Lickimat/mock_warehouse.py), [HANDOFF.md](../../Lickimat/HANDOFF.md), [CHANGE_warehouse_stock.md](../../Lickimat/CHANGE_warehouse_stock.md)
