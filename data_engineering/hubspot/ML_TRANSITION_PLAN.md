# From LLM labelling run to production: ML classifiers + LLM for the hard cases

*Updated 2026-12-15 following architecture review and user decisions (available GPU setup, historical SC Engagement Lists, multi-BU feature store goal, and dropping `outcome` from the LLM). See `CLAUDE_HANDOFF_PLAN.md` for the immediate engineering workstreams.*

## Goal

Build a single hybrid pipeline that handles both the **2021–2025 historical backfill (~80k–100k threads)** and **ongoing production** cheaply, accurately, and independently of any single CRM export format:

- **Tier 1 (Local GPU Classifier — ModernBERT + Tabular LightGBM)** handles the ~60–75% routine threads (topic, subtopic, nature, sentiment, and calibrated signal screens) without touching an LLM.
- **Tier 2 (Local GPU LLM via vLLM + constrained JSON, or Enterprise API if later approved)** runs *only* on the ~25–40% threads where a signal screen fires or Tier 1 confidence is low—confirming signals and extracting `signal_emails`, `complaint_target`, `complaint_severity`, `churn_threat`, `praise_target`, `reduce_reason`, and `summary`.
- **Claude Teams** shifts from bulk labeling to a **5% QA auditor** and hard-edge-case reviewer.
- **Outputs** feed (1) a **daily operational alerts queue**, (2) a **shared multi-BU feature store** (`client_month_features.parquet`, `staff_month_features.parquet`), and (3) a **trained predictive churn model** (LightGBM / survival model trained against historical `SC Engagement List` disengagements, replacing the rule-based `churn_risk()`).

The ~19,900 LLM-labelled 2026 threads (`labels_v1.parquet`, tagged with regime masks) are the initial training set. The human validation sample (~350–450 threads: existing ~200 + targeted rare-signal & hard-negative checks) is the ground truth all models are judged against.

---

## Schema v3: Which layer owns which label

*Key shift from the 2026-12-07 plan:* Previously, requiring `outcome`, `client_sentiment`, `evidence`, and `summary` on every `client_conversation` thread meant 86% of threads still went to the LLM, negating classifier savings. In v3:
- **`outcome`** is dropped from the LLM (high noise, mutable in production; deduced from internal operational systems instead).
- **`stage`** is dropped from the LLM (derived deterministically from `topic` + historical `SC Engagement List` tenure/headcount).
- **`staff_involved`** is owned by deterministic `staff_mentions.py` (backed by historical `SC Engagement List`).
- **`summary`** and **`evidence`/`signal_emails`** are generated **only when a signal fires** (Tier 2), or on-demand in the UI.
- **New churn/alerting fields:** `churn_threat` (account/vendor-level exit risk or hiring freeze—explicitly excluding single-staff performance terminations), `complaint_target` (`staff` / `cloudstaff` / `both`), and rubric-anchored binary `complaint_severity` (`routine_friction` | `severe_escalation`, replacing subjective 3-level severity after manual-label calibration showed domain-flipped LLM vs. human drift).
- **`subtopic`** is pruned & updated to ~38–42 high-volume, non-redundant classes (adding `billing/payment_or_remittance`, `hr_staff_welfare/workspace_and_setup`, `account_management/client_visits_and_sponsorship`, `offboarding_disengagement/staff_buyout`, `offboarding_disengagement/cloudstaff_dismissal`, `onboarding_it/reports_and_notifications`, and `sales_prospecting/client_referral`; see Approved Schema v3 Taxonomy Rules in `CLAUDE_HANDOFF_PLAN.md`).
- **Event vs. Client-Stance signal separation & `complaint` orthogonality:** `complaint` always co-fires with issue-type friction signals when dissatisfaction is expressed; Event Signals (`payment_problem`, `reduce_staff`, `replacement_staff`, `add_staff`) allow Cloudstaff/AR/HR recap quotes while Client-Stance Signals strictly require client-voiced quotes. `reduce_reason` adds `remote_or_model_fit` with an explicit multi-factor tie-breaker.
- **Point-in-time CRM context** (`client_status_pit`, `active_headcount`, `tenure_months`, `headcount_delta_90d` from historical `SC Engagement List`) is injected into both Tier 1 tabular features and Tier 2 prompt headers.

| Label / Feature | Owner | Notes |
|---|---|---|
| `topic` (14), `topic_2`, pruned `subtopic` (~35–40) | **Tier 1** (ModernBERT + LightGBM); Tier 2 on low confidence | Cross-BU routing taxonomy |
| `nature` | **Tier 1** (structural features + classifier) | Sender domains, roster match, automated headers |
| `client_sentiment` | **Tier 1** (ModernBERT); Tier 2 confirms when flagged | Moves off LLM for routine threads |
| `add_staff`, `replacement_staff`, `praise`, `urgent_request`, `payment_problem`, `staff_attendance_issue`, `staff_performance_issue` | **Tier 1** high-recall screen → **Tier 2** confirms positives & extracts `signal_emails` | Preserves precision + message-level timestamps |
| `complaint`, `churn_threat`, `competitor_or_insourcing`, `reduce_staff`, `escalation_to_management`, `notice_period_dispute`, `price_or_cost_pushback`, `staff_concern` | **Tier 1** high-recall screen → **Tier 2** confirms + extracts `signal_emails`, `complaint_target`, `complaint_severity`, `reduce_reason` | Core churn & operational alerting signals |
| `praise_target`, `reduce_reason`, `complaint_target`, `complaint_severity`, `summary`, `signal_emails` | **Tier 2** (only when parent signal fires) | Constrained JSON via vLLM + verbatim quote verification |
| `staff_involved` | **Deterministic** (`staff_mentions.py` + historical `SC Engagement List`) | ~90% precision on body/greeting, zero LLM tokens |
| `client_status_pit`, `stage` | **Deterministic** (`client_context.py` + `SC Engagement List` intervals) | Fixes prospect-vs-client ambiguity & boomerang clients |
| `outcome` | **Internal ops data** (reply timestamps, JR/ticket status, invoice payment, disengagement records, HubSpot activities) | Dropped from LLM |
| `churn_risk` | Temporary rule for short-term alerts → **Trained churn model** (LightGBM / survival model) | Learned directly from 2021–2026 email + CRM features vs. actual disengagements |

---

## Early baseline (2026-12-07, historical reference — has evaluation caveats)

`offload_baseline.py` (TF-IDF + logistic regression on the first 10,305 threads, 20% client-grouped holdout) gave initial directional signal:

- **Multi-class agreement (kept at 90% / 95%):** `nature` 86% (92%/76%), `topic` 79% (76%/61%), `stage` 74% (49%/27%), `client_sentiment` 68% (24%/8%), `subtopic` 61% (22%/14%), `outcome` 52% (1%/1%).
- **Signal screening (AUC / cleared at 95% recall):** `payment_problem` 0.99 / 92%, `staff_attendance_issue` 0.96 / 81%, `staff_performance_issue` 0.96 / 80%, `replacement_staff` 0.95 / 82%, `reduce_staff` 0.95 / 67%, `add_staff` 0.93 / 70%, `complaint` 0.91 / 59%, `escalation_to_management` 0.88 / 43%, `competitor_or_insourcing` 0.87 / 60%. Combined all-churn clear rate was only 22% with bag-of-words TF-IDF.

> **Fixed 2026-12-15 (code; not re-run yet), were known bugs in `offload_baseline.py`:** (1) `TfidfVectorizer.fit_transform()` was fit on all threads before splitting; (2) recall thresholds were tuned directly on the test fold `te` instead of a separate calibration fold (optimistically biasing rare-signal clear rates); (3) inputs came from un-enriched `batches/` rather than reply-ordered, UTC, pasted-marked text.

---

## Phase 0: Close out 2026, score human labels & harden data structures (Do Now)

1. **Score existing human labels (~200 threads)** via `labeler.py status`, `validate.py score`, `complaints.py score --human`, and a new `staff_mentions` scorer.
2. **Extend human validation to ~350–450 threads** (user decision 2026-12-15: built from scratch, not appended, as `validate.py sample` on `train_v1` cal+test clients): top up to 25–30 model positives per rare churn signal (precision) + 50–75 keyword/embedding hard negatives (recall) + v3 fields (`churn_threat`, `complaint_target`, `complaint_severity`).
3. **Freeze `work/datasets/labels_v1.parquet`** with explicit regime metadata (`batch_num`, `brief_version`, `input_mode`, `has_notice_period_dispute`, `has_signal_emails`, `label_source`) so training pipelines mask out partial-regime fields (especially `notice_period_dispute`, which is absent in `b000–b338`).
4. **Fix pipeline gaps before 2021–2025 ingestion:**
   - Canonical source-agnostic `raw_emails.parquet` schema (`extract_email.py` adapter) so HubSpot `.xlsx`, HubSpot API/CSV, or future 2026+ sources feed the same pipeline.
   - Include **2-message two-way threads** (`catalog.py` `messages >= 2` with client word floor—currently dropped between `worthwhile` and `unanswered`).
   - Deterministic `thread_key` (hash of root `mkey` or native thread ID) + cross-year threading support (preserving `mkey` compatibility).
   - Rebuild `signals.py` with `message_utc()` for reply times and `pasted.py` applied to `own`.
   - New `client_context.py` using historical `SC Engagement List` intervals for point-in-time `client_status_pit`, `active_headcount`, `tenure_months`, `headcount_delta_90d`, and historical `cs_staff` pools.

**Gate:** `labels_v1.parquet` frozen with regime masks; human precision/recall baseline recorded for every signal; pipeline hardened for multi-year ingestion.

---

## Phase 1: Unified training table (`work/datasets/train_v1.parquet`)

One row per thread, keyed by `thread_key` (and legacy `thread_id`):

- **Consistent full-text input:** Reconstructed from `message_signals.parquet` in reply-link order (`msg_order.py`) with UTC times (`message_utc()`), `pasted.py` markers, and a prepended CRM header (`[CLIENT_STATUS=existing_client | ACTIVE_SEATS=12 | TENURE=18m]`). Eliminates train-serve skew vs. stale digests.
- **Tabular & structural features:** message counts by party (`client`, `cs`, `cs_staff`), last-sender party, client word count, reply times (`p50`, `max`, unanswered client flag), apology counts by type, `complaint_kw` hits, `staff_mentions` counts, outside-thread follow-up type, and point-in-time `client_context` features.
- **v3 labels & loss masks:** Mapped via `schema_v3.py`, with boolean masks for `notice_period_dispute` (`b339+` / `fulltext_relabel`), `fulltext` signal density, and new v3 fields.
- **Splits:** Client-grouped 3-way split (**70% train / 15% calibration / 15% test**) so thresholds are never tuned on `test`, plus a temporal holdout flag for the latest 2 months.
- **Regime check:** Compare scrubbed (`b000–b119`) vs. original (`b120+`) and digest vs. `group1` full-text label distributions to verify whether scrubbed batches need down-weighting.

---

## Phase 2: Tier 1 classifiers on GPU (`train_tier1.py`)

First fix the leakage bugs in `offload_baseline.py` to establish a clean TF-IDF baseline, then progress through:

| Tier 1 Option | Architecture | Role |
|---|---|---|
| **A. TF-IDF + LogReg (fixed)** | Bag-of-words n-grams + tabular features | Fast sanity check & transparent feature weights |
| **B. Embeddings + LightGBM** | Frozen sentence encoder (`bge`/`e5`, pooled full thread + last client msg + last CS msg) + tabular features → LightGBM | Fast semantic baseline; reusable embeddings for similar-thread search |
| **C. ModernBERT + LightGBM (Primary)** | Fine-tuned **ModernBERT-base/large (8,192-token context)** with multi-task heads (softmax for `topic`/`subtopic`/`sentiment`/`nature`, masked BCE for signals) + LightGBM meta-layer combining encoder probabilities with tabular CRM/email features | Eliminates DistilBERT's 512-token truncation problem on long threads; strongest signal screen |

**Evaluation (on `test` and human validation set):**
- Per-label macro-F1, per-signal precision/recall/PR-AUC, and reliability/calibration curves (calibrated on `cal` via temperature scaling or isotonic regression).
- **Joint Tier 1 clear rate:** share of threads cleared of *all* signals (at target recall, e.g. 95%+) AND above confidence threshold for `topic`/`client_sentiment`.

---

## Phase 3: Tier 2 local GPU LLM (`local_llm.py`) & Routing

With a GPU available, Tier 2 runs a local open-weights instruct model via **vLLM** with **constrained JSON decoding** against `schema_v3.py` (zero schema errors, zero external data egress, zero spend-limit stalls). The OpenAI-compatible client remains trivially swappable to an enterprise API (Claude/Gemini/Bedrock/Vertex) if approved later.

1. **Benchmark zero-shot/few-shot first:** Evaluate a strong 14B–32B model (e.g., Qwen2.5/3 14B–32B or Gemma-3-27B, sized to GPU VRAM) with `BRIEF_V3` + CRM header directly on the human validation set vs. Sonnet.
   - *Why before LoRA fine-tuning?* Strong 27B–32B models with constrained JSON and explicit CRM context often approach Sonnet out-of-the-box without inheriting 2026 prompt inconsistencies or overfitting on ~164 `competitor_or_insourcing` examples.
2. **LoRA fine-tune only if needed:** If zero-shot trails Sonnet beyond the agreed margin on the human set (especially on rare churn signals), fine-tune with QLoRA/LoRA—ideally after 2021–2025 adds ~5× more rare-signal examples.
3. **Verbatim check:** Run `evidence_check` automatically on every Tier 2 output; retry once on any non-verbatim quote.
4. **Routing rule (thresholds set on `cal`):**
   - Route to Tier 2 if **any** signal probability ≥ its recall-calibrated threshold, OR `topic`/`client_sentiment` confidence < threshold.
   - Otherwise accept Tier 1 labels directly (no LLM call, no `summary` generated).
   - Record per-field `label_source` (`tier1_ml` / `tier2_llm`) and calibrated confidence on every row.

---

## Phase 4: 2021–2025 Backfill & Production Pipeline

### 2021–2025 Backfill (~80k–100k threads)
1. Extract 2021–2025 HubSpot exports into `raw_emails.parquet` and run cross-year `threads.py` → `signals.py` → `catalog.py` → `staff_mentions.py` together with 2026 (preserving `mkey`s).
2. Run Tier 1 across all 2021–2025 threads (hours on GPU).
3. Run Tier 2 (vLLM batch) on the ~25–40% routed threads (or 100% if GPU throughput permits).
4. Hand-validate **~100–120 threads sampled across 2021–2024** in `labeler/` to measure temporal drift and verify historical domain/staff matching.

### Production Architecture

| Step | Today | Production |
|---|---|---|
| Ingest | `extract_email.py` manual `.xlsx` | Scheduled adapter writing canonical `raw_emails.parquet` (supports HubSpot `.xlsx`, API/CSV, or future 2026+ source) |
| Threading & Context | Full batch `threads.py` / `signals.py` | Incremental update into DuckDB/Postgres or partitioned Parquet keyed by stable `(thread_key, mkey)` + point-in-time `SC Engagement List` context |
| Tier 1 | — | `classify_tier1.py`: versioned ModernBERT + LightGBM on GPU |
| Tier 2 | Manual Claude Teams waves | Local vLLM batch service (`local_llm.py`) with `schema_v3.py` constrained JSON + automatic verbatim quote check (or enterprise API drop-in) |
| Operational Alerts | — | `alerts_queue.parquet` / webhook: daily alerts on `complaint_severity == "severe_escalation"`, `churn_threat`, `competitor_or_insourcing`, `escalation_to_management`, `notice_period_dispute`, or SLA-breached unanswered client emails; deduplicated on `(thread_key, mkey, signal)` |
| Feature Store | `labels.parquet`, `export.py`, Explorer | `client_month_features.parquet` & `staff_month_features.parquet`: message-timestamped signals (zero temporal leakage), reply-time percentiles, silence/volume-drop ratios, `new_contact` turnover, `staff_mentions`—shared across BUs |
| Churn Model | Hand-coded `churn_risk()` rule | Trained LightGBM / survival model on 2021–2026 `client_month_features` + billing/NPS predicting 30/60/90-day disengagements from `SC Engagement List` |

---

## Phase 5: Monitoring & Governance

- **Audit sample:** Each week, route a 5% random sample of Tier 1-cleared threads through Tier 2 (and periodically audit a small slice with Claude Teams) to catch silent recall drift.
- **Distribution drift:** Track weekly class shares per `topic`, `client_sentiment`, and `signal`; alert on shifts beyond control limits.
- **Quarterly human QA:** Hand-label ~50–75 churn-focused threads per quarter in `labeler/`, then retrain Tier 1 (and LoRA if used) on versioned dataset snapshots.

---

## Open Decisions Still Needed

1. **GPU hardware specs (VRAM / card count):** Determines Tier 2 model size (14B vs. 27B–32B vs. 70B) and ModernBERT batch size.
2. **Target margins & SLA:** Acceptable precision/recall floor for Tier 1 routing on churn signals, and desired production refresh cadence (daily for operational alerts vs. weekly/monthly for BI/churn scoring).
3. **2021–2025 export timing & format:** Whether 2021–2025 HubSpot exports can be pulled as CSV/API (preserving exact `hs_timestamp` and avoiding the 32k-char Excel cap) or will also be `.xlsx`.
