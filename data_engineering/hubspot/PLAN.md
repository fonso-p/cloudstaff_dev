# HubSpot Email Analysis: Central Plan (Schema v3, 2021–2025 Backfill & Production ML)

*Single source of truth for architecture, locked Schema v3 rules, active workstreams, and production rollout (consolidated 2026-12-15 from `CLAUDE_HANDOFF_PLAN.md` and `ML_TRANSITION_PLAN.md`).*
*See `HANDOFF.md` for repo paths, script reference, and gotchas; `LABEL_CATALOG.md` for the `labels.parquet` data dictionary; `FULL_RUN.md` for the 2026 LLM run archive.*

---

## 1. Strategic Context & Target Architecture

### Decisions Locked (2026-12-15, refined 2026-12-16)
- **Data sources:** 2021–2025 will come from HubSpot; early 2026 is HubSpot, though the source may change later. Ingestion must decouple from HubSpot `.xlsx` quirks via a canonical `raw_emails.parquet` schema and stable `thread_key`.
- **Compute & LLM governance:** Claude Teams (in-session agents) is approved; external API approval is undecided. **An in-house GPU setup is ready and available**, with no strict mandate that models must stay in-house.
- **Downstream consumers & scope boundary:** Short-term: **daily operational alerts (`alerts_queue.parquet`)** and a **reusable multi-BU feature store** (`client_month_features.parquet`, `staff_month_features.parquet` for Recruitment, Billing, HR, IT, Account Management). Downstream **predictive churn modeling** is currently out of scope / owned separately—our contract ends cleanly at delivering leak-free, MES-governed labels, alerts, and feature store tables.
- **Outcomes:** `outcome` is **dropped from the LLM** (noisy, mutable, 94% of pre-`b369` errors were timestamp ordering) and deduced from internal operational systems instead (reply timestamps, JR/ticket status, invoice payment, disengagement records, HubSpot activities).
- **Strictly causal historical context (`causal=True`):** `SC Engagement List2026-11-15 09_48_04.xlsx` is **cumulative back to 2014** (31,331 engagements; 2,000–3,800 disengagements/year). All ML training, inference, and feature-store tables use strictly causal `client_status_pit` (`existing_client`, `former_client`, `not_yet_staffed`, `unmatched`; no retrospective `prospect_at_time`, `boomerang_inactive`, or `days_to_first_start`) so training–serving skew is zero.
- **Calibration standard:** All binary signal screens use **split-conformal finite-sample thresholds** (fixing small-`n` rare-signal under-coverage) and all multi-class selective-prediction cutoffs use **Wilson lower bounds** (implemented in `models/audit_routing.py`).
- **GPU hold:** CPU models (Model 1 baseline + 3-round full-context Model 2 LightGBM) are complete. **GPU runs (local vLLM Tier 2 & optional ModernBERT-8k) remain on hold** pending WS 1.2 human validation labels and GPU specs.

### Two-Tier Hybrid Architecture & Split Routing Policy
One pipeline handles both the **2021–2025 historical backfill (~80k–100k threads)** and **ongoing production**, with routing split explicitly to avoid the all-signal union collapse (`models/audit_routing.py` proved routing on the union of all 14 signals at 95% recall clears only **8.7%** of threads):

1. **Tier 1 — Fast Local Classifier (Full-Context Stacking + LightGBM on CPU, optionally upgraded to ModernBERT-8k + LightGBM on GPU):**
   - Runs on every thread, ingesting 100% untruncated speaker-attributed text + strictly causal CRM header + tabular/structural features.
   - **Tier-1-Owned targets (ML-only unless thread is already routed by Policy B):** `topic`, `topic_2`, pruned `subtopic`, `nature`, `client_sentiment`, plus high-AUC operational/growth signals (`payment_problem` 0.995, `replacement_staff` 0.975, `urgent_request` 0.956, `add_staff` 0.945, `praise` 0.896) for BI/feature-store counts. Do **not** route to Tier 2 on low-confidence `client_sentiment`.
   - **Tier-2-Gated screen (`Policy B`: `any_client_friction ∪ reduce_staff` + `churn_threat`):** Uses 3-band triage (`Band 1` auto-clear negative via split-conformal ~95% recall floor → clears **~51%** cleanly; `Band 2` uncertain gray zone **~27–49%** → Tier 2 LLM; `Band 3` high-precision auto-positive → ML-handled for BI counts, or sent to Tier 2 when verbatim quotes/severity/summary are needed).
2. **Tier 2 — Local GPU LLM (vLLM + constrained JSON via `schema_v3.py`, swappable to Enterprise API later):**
   - Runs **only** on `Policy B`-routed threads (~27–49% depending on whether Band 3 requires quotes).
   - Confirms signals and extracts `signal_emails`, `complaint_target`, `complaint_severity`, `churn_threat`, `praise_target`, `reduce_reason`, and `summary`, with automatic verbatim quote verification.
   - Benchmarked zero-shot/few-shot (14B–32B open-weights model sized to VRAM) against the WS 1.2 human validation set first, then used to generate clean **Schema v3 teacher labels (`train_v2.parquet`)** before retraining Tier 1.
3. **Claude Teams:** Shifts from bulk labeling to a **weekly 5% Band 1/3 QA auditor** and hard-edge-case reviewer.
4. **Downstream Outputs:**
   - **Daily Operational Alerts (`alerts_queue.parquet`)**: deduplicated on `(thread_key, mkey, signal)`.
   - **Multi-BU Feature Store (`client_month_features.parquet`, `staff_month_features.parquet`)**: message-timestamped signals (zero temporal leakage), causal silence/volume-drop ratios, reply-time percentiles, champion turnover, `staff_mentions`—ready for BI and any external downstream churn model.

---

## 2. Empirical Audit Findings & Required Training Masks

*(Full 220-case audit tables exported to `work/validation/`: `audit_scrubbed_100.parquet`, `audit_taxonomy_100.parquet`, `audit_manual_complaints_20.parquet`, and `Audit - Scrubbed & Taxonomy (220 cases).xlsx`.)*

1. **Human validation reality (`complaints_scored.parquet`):**
   - Existing manual labels are **217 single-email complaint labels** (`Client complaints - validation sample.xlsx`), 17/238 `staff_mentions` rows (all `ambiguous`), and **0 human-labeled threads**.
   - `complaints.py` vs. human (weighted to keyword net): client precision **75%**, recall **89%**; `cs_staff` precision **46%**; `churn_threat` precision **38%** (8/21), recall **66%**; 3-level `severity` agrees **62%** (domain-flipped drift: LLMs rate billing/responsiveness higher and staff performance lower than humans).
   - Full-run `complaint` alone covers only **62%** of human-confirmed complaint emails (**56%** on 50 random scrubbed threads), rising to **82%** with `staff_performance_issue` + `staff_attendance_issue` and **91%** with `payment_problem` + `price_or_cost_pushback`.
2. **5,400-thread statistical & 100-thread manual audit of scrubbed batches (`b000–b119`):**
   - Unbiased A/B (`b000–b119` vs. original v2.1 `b120–b278`) shows **no significant shift** on `topic` (100% manual audit accuracy), `client_sentiment` (91%), or core signals (`complaint`, `reduce_staff`, `add_staff`, `praise`, `payment_problem`, etc.). Scrubbing clearly hurt labeling on only **1/100** threads.
   - `date_only_order` caused **15/16 wrong outcomes (94%)** and **9/10 misleading summaries** in pre-`b369` digests (`outcome` only 70% accurate on 50 random threads).
   - **PII warning on `scrub.py`:** Automated scan found **14.2%** own-client-name leaks; manual reading of 100 threads found obvious PII leaks in **72/100** (company names in signatures/banners, street addresses, surnames/candidate names, isolated BSB/phone codes). Do **not** rely on current `scrub.py` for an external API; use the in-house GPU.
3. **Mandatory `train_v1.parquet` masks (implemented in `build_training_table.py` & `offload_baseline.py`):**
   - **Drop LLM `staff_involved` on `b000–b119`** (collapsed 3× under scrubbing: `20.8%` vs. `61.2%`; CSID `13.9%` vs. `38.3%`); use deterministic `staff_mentions.py` globally.
   - **Mask `b000–b049`** for `competitor_or_insourcing` (pre-tightening prospect/partner FPs; 1.06% vs. 0.71%, p=0.04).
   - **Mask `b000–b119`** for `nature` (`client_conversation` -2.06pp, `mostly_internal_cloudstaff` 2.5× higher, p=0.0005).
   - **Mask `b000–b338`** (unless `fulltext_relabel`) for `notice_period_dispute`.
   - **Mask `digest_hid_messages & (label_source != "fulltext_relabel")`** (1,043 unfinished `group1` threads) from signal training/eval.
   - **Composite `any_client_friction` target** included in `train_v1.parquet` (25.0% prevalence) so Tier 1's complaint/friction screen does not inherit the 62% single-flag ceiling.

---

## 3. Locked Schema v3 Specification (`schema_v3.py`)

### Field Ownership

| Label / Feature | Owner | Notes |
|---|---|---|
| `topic` (14), `topic_2` (`!= topic`), pruned `subtopic` (~38–42) | **Tier 1** (ModernBERT + LightGBM); Tier 2 on low confidence | Cross-BU routing taxonomy |
| `nature` | **Tier 1** (structural features + classifier) | `mixed` formally defined (Rule 9) |
| `client_sentiment` | **Tier 1** (ModernBERT); Tier 2 confirms when flagged | Moves off LLM for routine threads |
| All 15 `signals` (14 existing + `churn_threat`) | **Tier 1** high-recall screen (+ `any_client_friction`) → **Tier 2** confirms | Message-level `signal_emails` standard from day one |
| `complaint_target` (`staff`/`cloudstaff`/`both`), `complaint_severity` (`routine_friction`/`severe_escalation`), `praise_target`, `reduce_reason` (11 values), `summary`, `signal_emails` | **Tier 2** (only when parent signal fires) | Constrained JSON via vLLM + verbatim quote verification |
| `staff_involved` | **Deterministic** (`staff_mentions.py` + cumulative `SC Engagement List`) | Zero LLM tokens |
| `client_status_pit`, `stage`, CRM context | **Deterministic** (`client_context.py` + `SC Engagement List`) | Fixes prospect-vs-client ambiguity & 56 boomerang clients |
| `outcome` | **Internal ops data** | Dropped from LLM |
| `churn_risk` | Temporary rule (`churn_risk_v3`) for short-term alerts → **Trained churn model** | Replaced once 2021–2026 disengagements are modeled |

### 10 Locked Taxonomy Rules (User Approved 2026-12-15, implemented in `schema_v3.py`)

1. **Event Signals vs. Client-Stance Signals (Speaker Rule):**
   - *Event Signals* (`payment_problem`, `reduce_staff`, `replacement_staff`, `add_staff`): valid from Cloudstaff/AR/HR recaps or confirmations when a real event actually occurred (never from speculative/past-tense background remarks or unconfirmed offers).
   - *Client-Stance Signals* (`complaint`, `praise`, `price_or_cost_pushback`, `churn_threat`, `competitor_or_insourcing`, `notice_period_dispute`, `urgent_request`): **strictly client-voiced** (quotes from client messages only).
   - `staff_concern`: strictly offshore-staff-voiced (`cs_staff` / staff on client domain).
   - Note on `cloudstaff_voice`: client-side HR/intermediary contacts referring to their end-client as "the client" are NOT `cloudstaff_voice`.
2. **`complaint` Orthogonality & Exclusions:**
   - Always co-fire `complaint` whenever the client expresses dissatisfaction—even if `staff_performance_issue`, `staff_attendance_issue`, `price_or_cost_pushback`, `payment_problem`, or `notice_period_dispute` is also set.
   - Exclude: (a) warm/constructive coaching, (b) polite one-off factual error reports or broken-link heads-ups, and (c) complaints about the client's *own* third-party software or outgoing rival BPO.
   - Rubric-anchored binary `complaint_severity`: `routine_friction` vs. `severe_escalation` (management escalation, refund/credit demand, account/contract threat, or repeated unresolved chase).
3. **`churn_threat` & `competitor_or_insourcing`:**
   - `churn_threat`: restrict strictly to **account/vendor-level exit risk OR a hiring freeze**; explicitly exclude single-staff performance terminations.
   - `competitor_or_insourcing`: fire only when **active seats/spend or overall vendor relationship** are at risk; exclude routine unfilled-requisition cancellations (unless citing dissatisfaction with Cloudstaff) and transfers *from* rival BPOs *to* Cloudstaff.
4. **Headcount Signal Edge Cases:**
   - Replaced termination in same thread (net headcount = 0): `replacement_staff` **only** (no `reduce_staff`).
   - Client-initiated termination silent on replacement: fire `reduce_staff`.
   - Tentative/exploratory inquiries (buyout fee query, undecided client) and post-exit final-invoice threads: do **NOT** fire `reduce_staff`.
   - Former-client reactivation counts as `add_staff`; pre-start first-wave ramp on `prospect_at_time` and routine IT onboarding do **NOT** count as `add_staff`.
5. **`reduce_reason` Additions & Tie-Breaker:**
   - Add **`remote_or_model_fit`** (11 total reasons).
   - Priority tie-breaker: `service_or_billing_dissatisfaction` > `moving_to_competitor_or_inhouse` > `remote_or_model_fit` > `staff_performance` > `cost_or_budget` > `client_business_change` > `restructure` > `work_ended` > `resigned_not_replaced` > `not_stated` > `other`.
6. **`escalation_to_management` Threshold:** Restrict strictly to **conflict / unresolved-issue escalations** involving senior management/directors; exclude routine internal Cloudstaff ticket types ("HR Escalation"), proactive non-conflict reviews, and commercial pricing approvals.
7. **`price_or_cost_pushback` Scope:** Restrict to resistance against **Cloudstaff fees, rates, pay-rise costs, or billed charges**; exclude routine candidate salary caps during recruiting and standard contract-tier selection. May co-fire with `notice_period_dispute`.
8. **Referrals & Expansion vs. Recruitment:** Add `sales_prospecting / client_referral` for external referrals; keep `new_prospect` for cold pitches to shared-domain branches; switch from `expansion_discussion` to `recruitment` once a concrete JR or candidate search opens.
9. **`nature`, `praise`, & `staff_attendance_issue` Thresholds:**
   - Define `nature = "mixed"` (automated opener + human reply, OR client + internal Cloudstaff/staff multi-party chatter). Disallow `mostly_internal_cloudstaff` alongside client-stance signals.
   - Require actual **client concern** for `staff_attendance_issue` (not routine offshore-lead outage alerts met with appreciative replies).
   - Exclude bare courtesy thanks ("thanks for the quick turnaround") from `praise` (from the `cp_praise` spot-check).
10. **Schema v3 Subtopic Additions (alongside pruning <50/yr & signal-duplicating subtopics to ~38–42 total):**
    - `billing / payment_or_remittance`
    - `hr_staff_welfare / workspace_and_setup`
    - `account_management / client_visits_and_sponsorship`
    - `offboarding_disengagement / staff_buyout` and `cloudstaff_dismissal`
    - `onboarding_it / reports_and_notifications`
    - `sales_prospecting / client_referral`

---

## 4. Active Workstreams & Progress Checklist

*(Branch `ub-reason-llm-spotchecks`, head `e214146` + 2026-12-16 P0 audit fixes; commit only when the user asks.)*

### P0 Audit Hardening (2026-12-16) `[DONE]`
- [x] **Strictly causal `client_context.py` + `schema_v3.py` + `models/build_training_table.py`:** Default `causal=True` uses strictly `start <= as_of` (`existing_client`, `former_client`, `not_yet_staffed`, `unmatched`), eliminating 1,794 lookahead rows and 1,467 `FIRST_STAFF_START_IN_DAYS` headers from `train_v1.parquet` (`--retrospective` retained for offline cohort analysis). Rebuilt causal `client_context.parquet`, `train_v1.parquet`, `work/features/*` (with `competitor_or_insourcing`/`churn_threat` alerts restricted to `existing_client`), and `Thread labels - validation sample.xlsx`.
- [x] **Exact-UTC `pos == 0` fix (`threads.py` + `signals.py`):** Propagates `sent_is_utc=True` from `raw_emails.parquet` through `copies.parquet` and `signals.py:utc_by_mkey()` so exact CSV/API `hs_timestamp` values on unquoted newest messages are preserved and used as UTC references for 2021–2025 backfill.
- [x] **Validation & Labeler hardening (`validate.py`, `labeler/datasets.py`, `labeler/app.html`):** Orders `test`-split threads first in the blind workbook, enforces `mask_competitor_or_insourcing` in `score()`, adds `--split test` and `--preds <parquet|jsonl>` scoring for Tier 1 / Tier 2 models, removes duplicate `"other"` in `labeler/datasets.py`, and filters `subtopic` options dynamically by chosen `topic` (`options_by`).
- [x] **Joint Tier 1 routing & conformal audit (`models/audit_routing.py`):** Measured true joint routing on cached R2 `test` (2,384 unmasked threads): Policy B (`any_client_friction ∪ reduce_staff`, conformal) clears **50.7%** @ 95.7% friction / 97.8% reduce recall; taking the union of all 14 per-signal screens clears only **8.7%** (conformal) / **14.5%** (naive). Conformal thresholds also fixed rare-signal recall under-coverage (`staff_concern` 50.0% → 100%, `escalation_to_management` 84.8% → 90.9%, `reduce_staff` 90.0% → 93.3%). For GPU Tier 1, either add a direct `any_signal` composite head or scope Tier 2 to Policy B (or 100% if vLLM throughput allows).

### Step 1 — Validation Scoring, Provenance & `labels_v1` Freeze `[DONE]`
- [x] **WS 1.1:** Scored 217 manual complaint messages (`complaints.py score --run --write` → `work/validation/complaints_scored.parquet`) and added `staff_mentions.py --score`.
- [x] **WS 1.3:** Added provenance columns in `thread_sample.py merge`, spot-checked all 85 `cp_praise` additions (overrode 26 FPs in `fulltext/cp_overrides.json`), applied clean `cp` verdicts (`fulltext_relabel > cp_backfill > main_run`), enforced `topic_2 != topic` (repaired 19 records) and `praise` ↔ `praise_target` invariant, and froze `work/datasets/labels_v1.parquet` + manifest.
- [x] **WS 1.2:** `validate.py` rewritten for v3, `labeler/datasets.py` updated to v3, and `Thread labels - validation sample.xlsx` generated (**366 threads** from 5,171 eligible `cal`/`test` threads: `rare` 128, `common` 90, `random` 60, `hard` 60, `exit_proxy` 28) — ready for hand-labeling in `labeler/` and scoring via `validate.py score`.

### Step 2 — Pipeline & Data Structure Hardening `[DONE]`
- [x] **WS 2.2 (`thread_key.py` + `threads.py`):** Deterministic `thread_key` (`"t"` + sha256 of smallest link node `mkey|norm_subject`) written to `threads/thread_keys.parquet` (140,878 threads + all 19,907 labeled threads keyed on content); `thread_key.py map` verified at 98.7–100%.
- [x] **WS 2.3 (`catalog.py`):** Added `short_two_way` (**2,070** 2-message two-way threads across 452 clients, client ≥10 words or complaint kw/apology). Ready to stage later via `thread_sample.py prep --all --append --short-two-way`.
- [x] **WS 2.4 (`signals.py` + `client_context.py`):** Rebuilt `signals.py` with `pasted.py` dropped from `own` and **DST-aware learned IANA timezones** (`CANDIDATE_ZONES`, 3,511 quoters; 51,115 reply pairs, median reply 3.42h → **2.76h**, within 4h 51.8% → **55.6%**). Built `client_context.py` → `full_run/client_context.parquet` from cumulative `SC Engagement List` (2014–2026; catches 56 boomerang clients).

### Step 3 — Schema v3 & Unified Training Table `[DONE]`
- [x] **WS 3.1 (`schema_v3.py`):** Pydantic models (`Tier1Labels`, `Tier2Labels`, `FullLabels`), `json_schema()` for vLLM `guided_json`, `brief_v3()`, `from_v2()` mapper, `crm_header()`, `any_client_friction()`, `churn_risk_v3()`. `check-v2` passes on all 19,907 mapped rows (`any_client_friction` = 25.0%); array-safe `any_client_friction` / `churn_risk_v3` fixed for Parquet list columns.
- [x] **WS 3.2 (`models/build_training_table.py`):** Built & verified `work/datasets/train_v1.parquet` + `train_v1.manifest.json` (**19,907** rows; client-hash split `train` 14,461 / `cal` 2,932 / `test` 2,514; `temporal_holdout` 5,146 from 2026-09-15; full reply-ordered text + CRM header, `f_*` features, `y_*` v3 targets, `mask_*` regime masks).

### Step 4 — Leak-Free Baseline `[DONE]`
- [x] **WS 4.1 (`models/offload_baseline.py`):** Fixed all 3 leakage bugs from the Dec 7 early baseline (reads `train_v1.parquet`, fits TF-IDF strictly on `train`, chooses thresholds on `cal`, reports on `test`, respects all `mask_*` columns, adds `any_client_friction`).
- [x] **Model 1 CPU run complete (2026-12-15, leak-free on 14,461 train / 2,932 cal / 2,514 test):**
  - Multi-class agreement (test): `nature` **85.0%** (keeps 96.1% @ 90%), `topic` **78.7%** (keeps 82.9% @ 90%), `client_sentiment` **66.6%**, `subtopic` (36 classes) **66.3%**.
  - Signals (test AUC): `any_client_friction` **0.925** (clears **48.8%** @ 94.7% recall; 23.5% @ 99.6% recall), `payment_problem` **0.990**, `replacement_staff` **0.959**, `reduce_staff` **0.947**, `staff_attendance_issue` **0.947**, `add_staff` **0.946**, `staff_performance_issue` **0.944**, `price_or_cost_pushback` **0.933**, `escalation_to_management` **0.928**, `urgent_request` **0.917**, `complaint` **0.916** (clears 55.7% @ 94.2% recall), `notice_period_dispute` **0.905**, `competitor_or_insourcing` **0.883**, `staff_concern` **0.883**, `praise` **0.868**.

### Step 5 — Tier 1 & Tier 2 Models `[4a FULL-CONTEXT 3 ROUNDS DONE ON CPU; GPU 4b & 4.3 ON HOLD]`
- [x] **WS 4.2 Option 4a (`models/train_tier1.py`, 3-round full-context CPU iteration 2026-12-15):** Iterated from 256-token frozen `bge-small` (R0) → 100% untruncated speaker views + multi-view LSA + Schema-v3 domain cues + 5-fold client-grouped LightGBM (R1) → speaker-aware multi-view full-context OOF stacking (`full`, `client`-only, `subj+cs`, `staff`-only, `bge`) → LightGBM (R2) → Stage-2 cross-target meta-stacking + prevalence-adaptive rare-signal regularization + analytical friction router + TRAIN-OOF-selected z-scored logit blend (R3). All caches & metrics saved in `work/models/`.
  - **Progression (Test Split, leak-free; `cal` untouched for cutoffs):**
    - `topic` (14 cls): Model 1 `78.7%` → R0 `72.4%` → R1 `79.7%` → R2 `84.1%` → **R3 `84.4%`** (`kept@90%` **91.0%**)
    - `subtopic` (36 cls): Model 1 `66.3%` → R0 `55.5%` → R1 `67.2%` → **R2 `73.2%`** / R3 `72.6%` (`kept@90%` **58.7%**, `kept@95%` **39.6%**)
    - `nature` (6 cls): Model 1 `85.0%` → R0 `84.9%` → R1 `85.4%` → R2 `86.2%` → **R3 `86.5%`** (`kept@90%` **98.7%**)
    - `client_sentiment` (4 cls): Model 1 `66.6%` → R0 `61.2%` → R1 `66.1%` → R2 `69.5%` → **R3 `69.5%`** (`kept@90%` **31.8%**)
    - Mean Signal AUC (15 targets): Model 1 `0.927` → R0 `0.783` → R1 `0.9034` → R2 `0.9416` → **R3 `0.9438`**
    - `any_client_friction`: Model 1 `0.925` (clears 48.8% @ 94.7% rec) → R0 `0.888` → R1 `0.923` → R2 `0.941` → **R3 `0.942`** (temporal holdout **`0.9509`**; clears **54.9%** @ **95.4%** actual recall, **34.0%** @ **98.8%** recall).
  - **Key takeaway:** Full-context speaker-aware stacking + LightGBM now **strongly outperforms Model 1 (TF-IDF) on CPU** (+5.7pp topic, +6.3–6.9pp subtopic, +2.9pp sentiment, +0.017 mean signal AUC, +6.1pp friction clear rate), setting a very high bar for GPU ModernBERT (4b).
  - **3-Band ML/LLM Triage Routing Strategy (recorded 2026-12-16; thresholds on `cal`, evaluated on `test`):**
    - **Band 1 — Confident Negative (ML Auto-Clear):** `score < t_low` (set on `cal` for ~95% recall) → ML labels **No Signal** and skips the LLM.
    - **Band 2 — Gray Zone (Route to Tier 2 LLM):** `t_low <= score < t_high` (uncertain middle, ~10–30% positive rate) → **send to Tier 2 LLM**.
    - **Band 3 — Confident Positive (ML Auto-Positive):** `score >= t_high` (set on `cal` for ≥85% or ≥90% precision) → ML can **auto-label Positive** directly for feature-store/BI counts *(still send Band 3 to Tier 2 if verbatim `signal_emails` quotes, `complaint_severity`, `reduce_reason`, or `summary` are required)*.
    - **Empirical `test` bands (full-context Model 2):**
      - `any_client_friction` (23.6% prev): **Band 1 = 53.4%** (95.7% overall recall) | **Band 3 (@85% cal) = 19.3%** @ **83.9% prec** (`15.9%` @ **88.4% prec** at 90% cal) | **Band 2 → LLM = 27.3%** → **72.7% ML-handled at 94.3% accuracy**.
      - `payment_problem` (5.9% prev): **Band 1 = 91.9%** (96.5% rec) | **Band 3 = 5.7%** @ **87.5% prec** (`4.9%` @ **92.2%**) | **Band 2 → LLM = 2.3%** → **97.7% ML-handled at 99.1% accuracy**.
      - **3-band capable signals** (reach ~84–95% test precision in Band 3): `any_client_friction`, `payment_problem`, `reduce_staff` (1.2% @ 89.3%; 0.8% @ 94.4%), `staff_attendance_issue` (1.1% @ 92.6%; 0.8% @ 95.0%), `urgent_request` (1.3% @ 90.0%), `add_staff` (1.3% @ 84.4%), `replacement_staff` (0.4% @ 88.9%), plus `complaint` (4.5% @ 82.4% at 90% cal) & `staff_performance_issue` (2.0% @ 87.5% at 90% cal).
      - **2-band signals** (low base rate → 0% hits ≥85% precision; ML clears 56–88% negatives in Band 1, LLM confirms all remaining 12–44%): `competitor_or_insourcing`, `staff_concern`, `escalation_to_management`, `notice_period_dispute`, `praise`, `price_or_cost_pushback`.
- [x] **WS 4.2a (`models/audit_routing.py` + Causal CRM Fix):** Verified joint routing policies (`Policy B`: `any_client_friction ∪ reduce_staff` clears **50.7%**; `Policy C` all-14 union clears only **8.7%**), implemented split-conformal & Wilson lower-bound calibration, and switched `client_context.py`, `schema_v3.py`, `build_features.py`, and `models/build_training_table.py` to strictly `causal=True` (`existing_client`, `former_client`, `not_yet_staffed`, `unmatched`).
- [ ] **Step 5.0 (Pre-GPU Blocker — Human Validation & Causal Re-Verify):**
  - Hand-label `Thread labels - validation sample.xlsx` in `labeler/` (366 threads, or an initial 150-thread sprint covering `rare` + `exit_proxy` + `hard` pools) and score via `validate.py score` to establish true Schema v3 human ground truth.
  - Re-run `models/train_tier1.py` once on the strictly causal `train_v1.parquet` using split-conformal & Wilson cutoffs as defaults so CPU Model 2's benchmark has zero CRM lookahead.
- [ ] **Step 5.0b — Sonnet v3 labelling in session (decided 2026-12-16, in progress):** the remaining 883 `group1` threads (g091–g211) and the 2,070 `short_two_way` threads (s01–s35) are labelled by in-session Sonnet agents on **brief v3** over full text with the causal CRM line (`fulltext.py`; FULL_RUN.md queues 3–4), so they need no second v3 pass. `merge` writes them as `schema_version` v3.0 rows, and `from_v2` / `train_v1` use them unmasked (`is_v3_label`; `churn_threat`, `complaint_target`, `complaint_severity`, new subtopics). These are the first native v3 labels: a seed for Tier 2 benchmarking and `train_v2`. `labels_v1` was re-frozen and `train_v1` rebuilt on 2026-12-16 (665/1,548 group1 relabelled); repeat both when the queues are done.
- [ ] **Step 5.1 — Tier 2 Local vLLM & Clean v3 Teacher Relabel (`models/local_llm.py` — GPU, on hold):**
  - Build OpenAI-compatible async batch client targeting local **vLLM** with `schema_v3.py` constrained JSON decoding + automatic `evidence_check` retry.
  - Benchmark zero-shot/few-shot open-weights model (14B–32B sized to VRAM) with `BRIEF_V3` AND CPU Model 2 against the **WS 1.2 human validation set** (plus the Sonnet full-text labels: 665 `group1` threads on v2.3, and the native v3 labels below as they land).
  - Run validated Tier 2 vLLM on GPU over the flagged ~8k threads to produce clean **Schema v3 teacher labels (`train_v2.parquet`)** covering `churn_threat`, `complaint_severity`, `complaint_target`, and the 7 new v3 subtopics.
- [ ] **Step 5.2 — Tier 1 v3 Retrain / Optional ModernBERT-8k (`models/train_tier1.py` — GPU, on hold):**
  - Retrain Tier 1 on true v3 `train_v2.parquet` (distilling clean v3 labels instead of noisy v2 labels).
  - Only invest in fine-tuning **ModernBERT-base/large (8,192-token context)** if CPU full-context LightGBM falls meaningfully short on the WS 1.2 human benchmark.

### Step 6 — Source-Agnostic Ingestion & Multi-BU Feature Store `[DONE]`
- [x] **WS 2.1 (`ingest_schema.py` + `extract_email.py` + `threads.py --raw`):** Implemented canonical `RAW_EMAILS_SCHEMA` (`raw_emails.parquet`), multi-file `--src` + `--raw-out` in `extract_email.py` (with header-based column detection and fractional-day exact-time detection), CSV/TSV/JSONL/HubSpot-API adapter (`ingest_schema.py from-csv`), legacy converter (`from-legacy`), validator (`validate`), and direct `threads.py --raw` consumption. Built & validated 2026 `work/pipeline/raw_emails.parquet` (**369,938 rows**, 595.4 MB, 0 errors).
- [x] **WS 4.4 (`build_features.py`):** Built downstream tables in `work/features/` (+ `features.manifest.json`) from `labels_v1` + `signal_messages.parquet` + `client_context.parquet` + `staff_mentions.parquet` + `responses.parquet` + `unanswered.parquet`:
  - `client_month_features.parquet`: **13,402 rows** (1,393 clients × 11 months, 2026-01..2026-11; 110 cols) — continuous monthly spine including **1,058 silent active months**, strictly causal trailing-90d volume & silence-ratio trends, message-timestamped signal events (7,706 exact msg-ts + 6,821 thread-last fallback; zero backward leakage), sentiment shares, reply-time p50/p90, `new_contact` + `new_client_senders` champion turnover, `role_on_hold_or_cancelled`, `staff_mentions` breadth, and 2,016 in-month disengagements.
  - `staff_month_features.parquet`: **22,569 rows** (5,938 unique staff across 779 clients; 27 cols) — per-staff mentions, `praise_target`, `complaint_target` (+ v2 staff-issue proxy), performance/attendance/concern flags, and engagement/disengagement flags.
  - `alerts_queue.parquet`: **816 rows** strictly deduplicated on `(thread_key, mkey, signal)` across 341 clients (`escalation_to_management` 332, `overdue_unanswered` 201, `competitor_or_insourcing` 147, `notice_period_dispute` 136; automatically fires `severe_escalation` & `churn_threat` once native v3 labels arrive).

### Step 7 — Production ML Framework (Uber MES Readiness) `[PLANNED BEFORE GO-LIVE]`
- [ ] **WS 7.1 — Versioned Inference Bundle (`models/predict_tier1.py`):** Serialize Tier 1 into versioned bundles (`work/models/bundles/tier1_vN/` containing fitted vectorizers, SVDs, LightGBM/ModernBERT artifacts, split-conformal `t_low`/`t_high` thresholds, Wilson cutoffs, and full lineage manifest: git SHA, dataset snapshot hash, schema version `v3.0`, and `test`/`holdout` metrics).
- [ ] **WS 7.2 — Automated MES Quality Gate (`models/mes_check.py` → `mes_scorecard.json`):** Compute Data-Plane + Control-Plane **PASS / WARN / FAIL** scorecard per release and scheduled batch: upstream data freshness & `raw_emails.parquet` schema gate, feature-serving PSI drift vs. `train` baseline, 3-band routing share drift, rolling 30-day offline human-eval recency, and weekly 5% Band 1/3 audit recall & precision.
- [ ] **WS 7.3 — Shadow-Deployment Runner (`work/shadow/`):** Score live incoming batches with candidate Tier 1 / Tier 2 versions in parallel with production—logging predictions, 3-band routing deltas, latency, and agreement with zero impact on `alerts_queue.parquet`—and promote only after passing all MES SLOs.

---

## 5. Part 2: 2021–2025 Backfill, Production Rollout & Monitoring

### 2021–2025 Backfill (~80k–100k threads, once exports arrive)
1. Extract 2021–2025 HubSpot exports into canonical `raw_emails.parquet` (prefer CSV/API if available to preserve `hs_timestamp` and avoid the 32,767-char Excel cap) and pass `ingest_schema.py validate`.
2. Run cross-year `threads.py --raw` (with stable `thread_key`, preserving `mkey`s) → `signals.py` → `catalog.py` (including `short_two_way`) → `client_context.py` (`causal=True`) → `staff_mentions.py`.
3. Run Tier 1 (`models/predict_tier1.py`) across all 2021–2025 threads using `Policy B` + 3-band triage routing.
4. Run Tier 2 (`models/local_llm.py` + `BRIEF_V3`) on `Policy B`-routed threads (or 100% if GPU throughput permits).
5. Hand-validate **~100–120 threads sampled across 2021–2024** in `labeler/` to verify historical accuracy and catch older domain/roster/template drift.
6. Build 2021–2026 `client_month_features.parquet`, `staff_month_features.parquet`, and `alerts_queue.parquet` for BI and downstream consumers *(predictive churn modeling owned separately)*.

### Production Target State

| Step | Today | Production |
|---|---|---|
| Ingest | `extract_email.py` / `ingest_schema.py` | Scheduled adapter writing canonical `raw_emails.parquet` + automated schema/freshness gate (`validate_raw_emails`) |
| Threading & Context | Full batch rebuild | Incremental state in DuckDB/Postgres or partitioned Parquet keyed by `(thread_key, mkey)` + strictly causal `client_context.py` |
| Tier 1 | 3-round full-context LightGBM (`models/train_tier1.py`) | Versioned Tier 1 bundle (`models/predict_tier1.py`, LightGBM or ModernBERT-8k) with split-conformal/Wilson `Policy B` 3-band routing |
| Tier 2 | Manual Claude Teams waves | Local vLLM batch service (`models/local_llm.py`) with `schema_v3.py` constrained JSON + quote retry (or enterprise API drop-in) |
| Alerts & Feature Store | `build_features.py` → `work/features/` | Daily `alerts_queue.parquet` + weekly/monthly `client_month_features.parquet` & `staff_month_features.parquet` |
| Quality & Release Gates | `models/audit_routing.py` | Automated Uber-MES scorecard (`models/mes_check.py`), shadow deployments (`work/shadow/`), and weekly 5% Band 1/3 audits |
| Downstream Churn Model | Out of current scope (`churn_risk_v3` temporary alert tag) | Owned separately; consumes 2021–2026 `client_month_features.parquet` + StaffCentral / PB4108 / NPS |

### Production ML Quality & Governance Framework (Modeled on Uber's Model Excellence Scores — MES)

*Reference architecture requested by user (2026-12-16): [Uber Engineering — Model Excellence Scores: Enhancing the Quality of Machine Learning Systems at Scale](https://www.uber.com/us/en/blog/enhancing-the-quality-of-machine-learning-systems-at-scale/).*

Move beyond one-off offline AUC checks to a **lifecycle-wide SRE-style SLI → SLO → PASS/FAIL scorecard** covering **Prototyping, Training, Deployment, and Prediction** across both **Data-Plane Quality** and **Control-Plane Safety**:

#### 1. Data-Plane Quality Indicators (Continuous SLIs / SLOs)
| Lifecycle Phase | Indicator (SLI) | HubSpot Production Implementation & Target SLO |
|---|---|---|
| **Data Validation & Freshness** | Upstream data quality, completeness & recency | Automated pre-inference gate on `raw_emails.parquet` (`ingest_schema.py validate`), `SC Engagement List`, and `staff_roster`: alert/halt on missing date partitions (like Sep 1–15), blank-body spikes, unmatched-domain spikes, or stale CRM snapshots beyond SLA. |
| **Feature-Serving Alignment** | Zero training–serving skew | Single shared feature pipeline (`threads.py` → `signals.py` → `client_context.py` → `build_features.py`) for both offline training snapshots and daily/weekly scoring; log feature null rates and distribution quantiles (PSI/KS) comparing live batches vs. `train_v1` baseline. |
| **Prediction & Distribution Drift** | Weekly class-share & score-band stability | Track weekly shares per `topic`, `client_sentiment`, `signal`, and **3-band triage volumes** (`Band 1` / `Band 2` / `Band 3`); alert on shifts beyond control limits (e.g., Band 2 LLM overflow >40% or sudden drop in `any_client_friction`). |
| **Online Accuracy / Triage Audit** | Recall & precision in Band 1 and Band 3 | Weekly **5% random audit sample** of Band 1-cleared threads (and a slice of Band 3 auto-positives) routed through Tier 2 / Claude Teams to measure real false-negative rate and Band 3 precision drift in production. |
| **Automated Retraining & Recency** | Model freshness & scheduled refresh | Versioned dataset snapshots (`train_vN.parquet` + manifest) incorporating quarterly human QA (`~50–75` churn-focused threads in `labeler/`) and fresh disengagements; scheduled/drift-triggered retraining pipeline with automatic promotion checks. |

#### 2. Control-Plane Safety Guardrails (Release Gates)
- **Reproducibility & Lineage:** Every trained model and feature build writes a machine-readable manifest (git SHA, dataset snapshot hash, schema version `v3.0`, feature list, split counts, `cal` thresholds `t_low`/`t_high`, and `test` + `temporal_holdout` metrics) so any production run is 100% reproducible.
- **Automated Unit, Schema & Leakage Tests:** CI/pre-run checks verifying `schema_v3.py` validation (speaker rules, `topic_2 != topic`, quote verbatim check), zero key duplicates across feature store & `alerts_queue`, causal trailing-90d windows, and zero client overlap across `train`/`cal`/`test`.
- **Rolling Offline Evaluation Coverage:** Every active Tier 1, Tier 2, and Churn model must pass automated offline evaluation on the held-out human benchmark (`Thread labels - validation sample.xlsx` + `temporal_holdout`) within a rolling window (e.g., 30 days) before deployment or renewal.
- **Shadow-Deployment Validation:** New model versions (e.g., ModernBERT-8k replacing CPU LightGBM, or a new vLLM prompt/checkpoint) run in **shadow mode** on live incoming HubSpot threads in parallel with the active production model—logging predictions, 3-band routing splits, latency, and agreement deltas with **zero impact on `alerts_queue.parquet`**—and promote only after passing all MES SLOs.
- **Unified Model Health Scorecard (`mes_scorecard.json` / dashboard):** Aggregate every indicator above into a single per-model **PASS / WARN / FAIL** health status (Data Freshness, Feature Skew, Offline Eval Recency, Shadow Coverage, Drift, Audit Recall/Precision, Retraining SLA) for engineering and leadership visibility.

---

## 6. Open Decisions Needed Later
1. **GPU hardware specs (VRAM / card count):** Needed before un-pausing Step 5 (determines Tier 2 model size: 14B vs. 27B–32B vs. 70B, and ModernBERT batch size).
2. **Production refresh cadence & SLA:** Daily for operational alerts vs. weekly/monthly for BI/churn scoring, and target Tier 1 recall/margin thresholds.
3. **2021–2025 export format & timing:** Whether 2021–2025 HubSpot exports can be pulled as CSV/API (preserving `hs_timestamp` and full bodies) or will also be `.xlsx`.
