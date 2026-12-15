# Engineering Handoff Plan: 2026 Hardening, Schema v3, 2021–2025 Backfill & Production ML

*Created: 2026-12-15. Handoff brief for a Claude session continuing `data_engineering/hubspot/`. Read `HANDOFF.md` and `ML_TRANSITION_PLAN.md` alongside this plan.*

## Strategic Context & User Decisions (2026-12-15)

- **Data sources:** 2021–2025 will come from HubSpot; early 2026 is HubSpot, though the source may change later. The ingestion layer must decouple from HubSpot `.xlsx` quirks via a canonical email schema.
- **Compute & LLM governance:** Claude Teams (in-session agents) is approved; external API approval is currently undecided. **An in-house GPU setup is ready and available**, with no strict mandate that models must stay in-house. This enables a **GPU-first two-tier architecture** (Tier 1: ModernBERT + LightGBM; Tier 2: local vLLM open-weights LLM with constrained JSON decoding), reserving Claude Teams for QA audits and hard edge cases.
- **Downstream goals:** Short-term: **predictive client churn modeling** and **operational alerts**. Medium-term: a **reusable multi-BU feature store** (Recruitment, Billing, HR, IT, Account Management).
- **Outcomes:** `outcome` will be **dropped from the LLM** and deduced from internal operational systems (reply state, JR/ticket status, invoice payment, disengagement records, HubSpot activities).
- **Historical context:** Historical **SC Engagement Lists** are available (enabling accurate point-in-time `client_status`, headcount, tenure, and `staff_mentions` across 2021–2025).
- **Human validation:** Step 1 revealed the existing ~200 labels are **217 single-email complaint labels** (`complaints_scored.parquet`), with **0 hand-labeled threads** and only 17/238 `staff_mentions` rows labeled. Step 1.2 must build `Thread labels - validation sample.xlsx` from scratch (~350–450 threads total: random + rare-signal positives + hard negatives).

## Empirical Findings from Step 1 & Scrubbed Audits (2026-12-15) — Must Incorporate

1. **Complaint orthogonality (`complaints_scored.parquet` + 100-thread manual audit):**
   - Full-run `complaint` alone covers only **62%** of human-confirmed complaint emails (56% on 50 random scrubbed threads), rising to **82%** with `staff_performance_issue` + `staff_attendance_issue` and **91%** with `payment_problem` + `price_or_cost_pushback`.
   - **Action:** In `schema_v3.py` / `BRIEF_V3`, make `complaint` explicitly **orthogonal** to issue-type friction signals. In `build_training_table.py`, add a composite `any_client_friction` target for the Tier 1 high-recall screen on 2026 labels so Tier 1 does not inherit the 62% ceiling.
2. **Over-triggering on `churn_threat` & `severity` (`complaints_scored.parquet`):**
   - `complaints.py`'s `churn_threat` had **38% precision** (8/21) and 66% recall; 3-level `severity` matched humans 62% of the time (over-rated 30%); `cs_staff` messages had only **46% complaint precision**.
   - **Action:** Tighten `churn_threat` strictly to **account/relationship-level exit risk** (not single-staff replacement), anchor `BRIEF_V3` with negative examples from `complaints_scored.parquet`'s false positives, and use a **rubric-anchored binary `complaint_severity`** (`routine_friction` vs. `severe_escalation`) instead of 3-level severity.
3. **5,400-thread statistical & 100-thread manual audit of scrubbed batches (`b000–b119`):**
   - **Core labels are reliable for ML training:** Unbiased A/B test (`b000–b119` vs. original v2.1 `b120–b278`) showed no significant shift on `topic` (100% manual audit accuracy), `client_sentiment` (91%), or core signals (`complaint`, `reduce_staff`, `add_staff`, `praise`, `payment_problem`, etc.). Scrubbing only clearly hurt labeling on **1/100** threads.
   - **Required `train_v1.parquet` masks:**
     - **Drop/mask LLM `staff_involved` on `b000–b119`:** dropped 3× under scrubbing (`20.8%` vs. `61.2%`; CSID `13.9%` vs. `38.3%`). Use deterministic `staff_mentions.py` globally.
     - **Mask `b000–b049` (or filter to `client_status == "existing_client"`) for `competitor_or_insourcing`** (pre-tightening prospect/partner FPs; 1.06% vs. 0.71%, p=0.04).
     - **Mask `b000–b119` when training `nature`** (`client_conversation` -2.06pp, `mostly_internal_cloudstaff` 2.5× higher, p=0.0005).
     - **Mask `digest_hid_messages & (label_source != "fulltext_relabel")`** (the remaining 1,043 unfinished `group1` threads) from signal training/eval.
     - **Apply `cp_complaint` / `cp_praise` in `merge`** (`fulltext_relabel > cp_backfill > main_run`, populating `evidence` from `signal_messages.parquet`), which fixes `b000–b119`'s 2.4× higher complaint drop rate (3.19% vs. 1.34%, p=0.024).
   - **Timestamp ordering (`date_only_order`) caused 15/16 wrong outcomes (94%) and 9/10 misleading summaries** in pre-`b369` batches (`outcome` was only 70% accurate on 50 random threads)—confirming we must drop `outcome` from the LLM and never train on pre-`msg_order.py` digests.
   - **PII warning on `scrub.py`:** Automated check found **14.2%** own-client-name leaks in `scrubbed/` digests; human reading of 100 threads found obvious PII leaks in **72/100** (company names in signatures/banners, street addresses, surnames/candidate names, isolated BSB/phone codes). Do **not** rely on current `scrub.py` for an external API; run Tier 1 + Tier 2 on the in-house GPU.
4. **100-thread taxonomy audit + 20 manual complaint-label audit (2026-12-15) — Bugs to fix directly:**
   *(Full 220-case audit tables exported to `work/validation/audit_scrubbed_100.parquet`, `audit_taxonomy_100.parquet`, `audit_manual_complaints_20.parquet`, and `Audit - Scrubbed & Taxonomy (220 cases).xlsx`.)*
   - **Validator bug (`th=157399`):** `validate()` currently accepts `topic_2 == topic`; enforce `topic_2 != topic` in both `thread_sample.py` and `schema_v3.py`.
   - **Orphaned `praise_target` (`th=127346`):** Enforce `(praise in signals) == (praise_target is not None)` after `merge` / `recheck`.
   - **`cp_praise` spot-check (`th=10679`):** Glaring `cp_praise=True` FP on a timesheet-fraud dismissal thread; spot-check the +85 newly added `cp_praise` rows before overlaying into `labels.parquet`.
   - **Domain-flipped severity calibration (`manual_20`):** Human rated billing/responsiveness/contract lower (`low`) than LLMs (`medium`/`high`) and staff performance higher (`medium`) than LLMs (`low`)—confirms moving to a rubric-anchored binary `complaint_severity`.
   - **`cloudstaff_voice` false positive (`th=74245`):** Client-side HR/intermediary contacts referring to their end-client as "the client" are NOT `cloudstaff_voice`.

## Approved Schema v3 Taxonomy Rules (Locked by User, 2026-12-15)

Incorporate ALL 10 approved rules into `schema_v3.py`, `BRIEF_V3`, and `validate.py`:

1. **Event Signals vs. Client-Stance Signals (Speaker Rule):**
   - **Event Signals** (`payment_problem`, `reduce_staff`, `replacement_staff`, `add_staff`): valid from Cloudstaff/AR/HR recaps or confirmations when a real event actually occurred (never from speculative/past-tense background remarks or unconfirmed Cloudstaff offers).
   - **Client-Stance Signals** (`complaint`, `praise`, `price_or_cost_pushback`, `churn_threat`, `competitor_or_insourcing`, `notice_period_dispute`, `urgent_request`): **strictly client-voiced** (quotes must come from client messages, never Cloudstaff messages).
   - `staff_concern`: strictly offshore-staff-voiced (`cs_staff` / staff writing from client domain).
2. **`complaint` Orthogonality & Exclusions:**
   - Always co-fire `complaint` whenever the client expresses dissatisfaction—even if `staff_performance_issue`, `staff_attendance_issue`, `price_or_cost_pushback`, `payment_problem`, or `notice_period_dispute` is also set.
   - **Exclude** from `complaint`: (a) warm/constructive coaching requests (`th=104553`), (b) polite one-off factual error reports or broken-link heads-ups (`th=77651`, `th=90893`), and (c) complaints about the client's *own* third-party software or outgoing rival BPO (`th=134113`, `th=73253`).
   - Add `complaint_target` (`staff` | `cloudstaff` | `both`) and rubric-anchored binary `complaint_severity` (`routine_friction` | `severe_escalation`: management escalation, refund/credit demand, account/contract threat, or repeated unresolved chase).
3. **`churn_threat` & `competitor_or_insourcing`:**
   - `churn_threat`: restrict strictly to **account/vendor-level exit risk OR a hiring freeze** (`th=75752`, `th=100005`); explicitly **exclude** single-staff performance terminations (`th=37472`).
   - `competitor_or_insourcing`: fire only when **active seats/spend or the overall vendor relationship** are at risk (or moving to a rival/in-house/direct-hire); **exclude** routine unfilled-requisition cancellations unless the client explicitly cites dissatisfaction with Cloudstaff, and exclude transfers *from* rival BPOs *to* Cloudstaff (`th=158402`).
4. **Headcount Signal Edge Cases (`add_staff`, `replacement_staff`, `reduce_staff`):**
   - Replaced termination in same thread (net headcount = 0, e.g. `th=18237`, `th=99191`): `replacement_staff` **only** (do NOT fire `reduce_staff`).
   - Client-initiated termination silent on replacement (`th=145744`, `th=5358`): fire `reduce_staff`.
   - Tentative/exploratory inquiries (buyout fee query `th=102787`, *"not sure if we'll keep outsourcing"* `th=130689`, undecided client `th=109067`) and post-exit final-invoice threads (`th=145101`): do **NOT** fire `reduce_staff` (use `churn_threat`/`competitor_or_insourcing` if applicable).
   - Former-client reactivation (`th=75685`) counts as `add_staff` (with `client_status_pit` tracked); pre-start first-wave ramp on `prospect_at_time` (`th=119211`) and routine IT onboarding (`th=122234`) do **NOT** count as `add_staff`.
5. **`reduce_reason` Additions & Tie-Breaker:**
   - Add **`remote_or_model_fit`** ("remote/offshore model not a fit", `th=98508`, `th=59917`).
   - Multi-factor tie-breaker priority: `service_or_billing_dissatisfaction` > `moving_to_competitor_or_inhouse` > `remote_or_model_fit` > `staff_performance` > `cost_or_budget` > `client_business_change` > `restructure` > `work_ended` > `resigned_not_replaced` > `not_stated` > `other`.
6. **`escalation_to_management` Threshold:**
   - Restrict strictly to **conflict / unresolved-issue escalations** involving senior management/directors (client-requested or Cloudstaff-escalated to resolve dissatisfaction). Exclude routine internal Cloudstaff ticket types ("HR Escalation" `th=141925`), proactive non-conflict reviews (`th=12542`), and routine commercial pricing approvals (`th=129291`).
7. **`price_or_cost_pushback` Scope:**
   - Restrict to resistance against **Cloudstaff fees, rates, pay-rise costs, or billed charges**. Exclude routine candidate salary budget caps during hiring (`th=96017`, `th=98495`) and standard contract-tier selection (`th=149787`). May co-fire with `notice_period_dispute` when notice *charges* are disputed.
8. **Referrals & Expansion vs. Recruitment:**
   - Add `sales_prospecting / client_referral` for existing clients introducing external referrals (`th=80453`, `th=101133`); keep `sales_prospecting / new_prospect` for cold pitches to independent shared-domain branches (`th=146690`, `th=151055`).
   - Use `sales_prospecting / expansion_discussion` only for pre-JR exploration; switch to `recruitment` once a concrete JR or candidate search opens.
9. **`nature` & Staff-Attendance Threshold:**
   - Formally define `nature = "mixed"` (automated opener + human reply, OR client + internal Cloudstaff/staff multi-party chatter).
   - Disallow `mostly_internal_cloudstaff` alongside client-stance signals (`th=133612`).
   - Require actual **client concern** for `staff_attendance_issue` (do NOT fire on routine offshore-lead outage alerts met with appreciative client replies, `th=106673`).
10. **Schema v3 Subtopic Additions (alongside pruning <50/yr & signal-duplicating subtopics to ~38–42 total):**
    - `billing / payment_or_remittance` (pre-due reminders & wire/remittance confirmations, `th=12008`)
    - `hr_staff_welfare / workspace_and_setup` (WFH/WFO, office seats, internal transfers, team perks, `th=116758`, `th=51324`, `th=61261`)
    - `account_management / client_visits_and_sponsorship` (site visits, travel, events/sponsorships, `th=74180`, `th=157895`, `th=56194`)
    - `offboarding_disengagement / staff_buyout` and `cloudstaff_dismissal` (`th=102787`, `th=10679`, `th=31284`)
    - `onboarding_it / reports_and_notifications` (automated portal/leave report subscriptions & notification bugs, `th=136071`, `th=151914`)
    - `sales_prospecting / client_referral` (`th=80453`, `th=101133`)

---

## Part 1: What Can Be Done RIGHT NOW (No Blockers)

Everything below can be implemented and verified immediately on the existing codebase and 2026 data—before 2021–2025 exports arrive and before external API decisions are made.

### Workstream 1: Score Existing Human Labels & Freeze 2026 Training Metadata

1. **Audit & score existing human validation workbooks**
   - Run `python data_engineering/hubspot/labeler/labeler.py status` to sync any pending JSON labels into Excel workbooks.
   - Score existing human labels with `validate.py score` and `complaints.py score --human`.
   - Add a `score` subcommand (or script) for `Staff mentions - validation sample.xlsx` (precision by match tier: sender, recipient, full_name, name, fuzzy).
2. **Extend `validate.py` for rare-signal precision & hard-negative recall**
   - Add `--append` mode to `validate.py sample` (keys on `th`, so `labeler/store.py` preserves all existing human answers).
   - Add two sampling pools:
     - **Rare-signal positives:** top up to 25–30 model-positive threads each for `competitor_or_insourcing`, `escalation_to_management`, `notice_period_dispute`, `reduce_staff`, and `staff_concern`.
     - **Hard negatives (~50–75 threads):** threads where the LLM predicted no signal, ranked by complaint/churn keyword hits or TF-IDF/embedding proximity to positive churn threads.
   - Add v3 validation columns (`churn_threat`, `complaint_target`, `complaint_severity`) to `validate.py` and `labeler/datasets.py`.
3. **Freeze `labels_v1.parquet` with explicit regime/provenance metadata (`thread_sample.py merge`)**
   - Currently `labels.parquet` mixes 6 labeling regimes across `b000–b442` (scrubbed vs. original text, old vs. new competitor definition, missing `notice_period_dispute` in `b000–b338`, truncated digests vs. `group1` full text).
   - Update `thread_sample.py merge` to attach provenance columns to every row:
     - `batch` (`b000`–`b442`), `batch_num` (int)
     - `brief_version` (`v2.1_pre_b050`, `v2.1_scrubbed`, `v2.1_original`, `v2.1_utc`, `v2.2`, `v2.3`, `v2.3_fulltext`)
     - `input_mode` (`scrubbed_digest`, `original_digest`, `fulltext`)
     - `has_notice_period_dispute` (`bool`: `batch_num >= 339` or `label_source == "fulltext_relabel"`)
     - `has_signal_emails` (`bool`: `batch_num >= 369` or `label_source == "fulltext_relabel"`)
   - Write frozen snapshot to `work/datasets/labels_v1.parquet` with a JSON manifest recording counts and batch ranges.

---

### Workstream 2: Pipeline & Data Structure Hardening (Multi-Year & Source-Agnostic)

1. **Define canonical ingestion schema (`ingest_schema.py` + `extract_email.py`)**
   - Introduce a source-agnostic `raw_emails.parquet` contract so HubSpot `.xlsx` (2021–2025), HubSpot API/CSV, or a future 2026+ system all feed the exact same downstream pipeline:
     ```
     source_system      string   # "hubspot_xlsx" | "hubspot_api" | ...
     source_year        int16
     source_row_id      string   # e.g. "2026:12345" or native email ID
     logged_utc         timestamp[ns, UTC] (nullable)
     logged_date        date32
     has_exact_time     bool
     owner_username     string
     from_email         string (nullable)
     to_emails          string (nullable, ";"-delimited)
     cc_emails          string (nullable, ";"-delimited)
     subject            string
     body               string
     body_chars         int32
     native_thread_id   string (nullable)
     native_company_id  string (nullable)
     ```
   - Update `extract_email.py` to accept multiple `--src` inputs and emit this schema (keeping a `--legacy` or compatibility view if needed for existing 2026 artifacts).
2. **Stable `thread_key` & multi-year threading (`threads.py`)**
   - Support multi-file / concatenated canonical inputs so 2021–2026 can be threaded together (avoiding split threads across Dec 31 / Jan 1).
   - **Preserve existing `mkey` format** (`sender|md5(norm_text[:400])[:16]`) so 2026 labels and `index.parquet` continue joining cleanly after a multi-year rebuild.
   - Add a deterministic **`thread_key`** (`sha256` prefix of the lexicographically smallest linkable `mkey` in the thread, or `native_thread_id` when present) alongside `thread_id`. Write `thread_id_map.parquet` mapping legacy 2026 `thread_id` → `thread_key` via shared `mkey`s.
3. **Fix the 2-message two-way thread blind spot (`catalog.py`, `followup.py`)**
   - Bug: `catalog.py` requires `messages >= 3` for `worthwhile`, while `followup.py` requires `cs_msgs == 0` for `unanswered`. Every 2-message client↔Cloudstaff exchange (e.g., concise complaint or termination notice + single Cloudstaff reply) is currently dropped from both.
   - Fix: In `catalog.py`, include 2-message two-way threads (`messages >= 2` with `words_client >= 10` or a signal/keyword hit) in `worthwhile` (or tag `run_group = "short_two_way"` so counts remain comparable with 2026 `v1`).
   - Optionally extend `followup.py` to also compute outside-thread follow-up notes for two-way threads whose last message is from the client (useful for operational SLA alerts and internal outcome derivation).
4. **Rebuild `signals.py` with existing fixes + historical point-in-time context (`client_context.py`)**
   - Update `signals.py` so `responses.parquet` uses `message_utc()` (learned per-quoter offsets) instead of the legacy Manila-only rule.
   - Re-run `signals.py` on 2026 so `pasted.py`'s `drop_pasted()` is materialized in `message_signals.parquet`.
   - Create **`client_context.py`** powered by the historical **SC Engagement List(s)** (replacing the static `first_eng`/`last_dis` logic in `thread_sample.py:client_status()`):
     - Given `(shortcode, as_of_date)`, compute exact point-in-time:
       - `active_headcount` (count of engagements with `start <= as_of_date` and (`end is NaT` or `end >= as_of_date`))
       - `client_status_pit`: `existing_client` (`active_headcount > 0`), `prospect_at_time` (no engagements yet, future engagement exists), `former_client` (prior engagements ended, none active now, no later re-engagement), `boomerang_inactive` (between engagements), `never_staffed`, `unmatched`
       - `tenure_months` (months since first engagement)
       - `headcount_delta_90d` and `headcount_delta_180d` (seat change leading up to `as_of_date`)
       - `historical_staff_pool`: active ±30d staff for `staff_mentions.py` and `cs_staff` identification across 2021–2025.

---

### Workstream 3: Label Schema v3 & Leak-Free Training Table

1. **Create `schema_v3.py` (Pydantic + JSON Schema + v2→v3 Mapper)**
   - Formalize the v3 schema so the exact same Pydantic models validate outputs **and** drive vLLM constrained JSON decoding:
     - **Tier 1 (Classifier-owned, always computed):**
       - `topic` (14 values), `topic_2` (14 or null; **must satisfy `topic_2 != topic`**)
       - `subtopic` (pruned & updated per Approved Rule 10 → ~38–42 high-volume, non-redundant values; document exact v2→v3 mapping dict)
       - `nature` (structural classifier, with `mixed` explicitly defined per Approved Rule 9)
       - `client_sentiment` (`positive`, `neutral`, `negative`, `mixed`)
       - `signal_probs`: calibrated probability per signal (+ composite `any_client_friction` screen for 2026 training)
     - **Tier 2 (LLM-owned, run only when a signal screen fires or Tier 1 confidence is low):**
       - Confirmed `signals` (14 existing + **`churn_threat`**, following Approved Rules 1–7)
       - `signal_emails`: `{signal: [{"n": int, "quote": str}]}` (message-level standard from day one)
       - `complaint_target`: `staff` | `cloudstaff` | `both` | `null` (when `complaint` present)
       - `complaint_severity`: `routine_friction` | `severe_escalation` | `null` (rubric-anchored binary, when `complaint` present)
       - `praise_target`: `staff` | `cloudstaff` | `both` | `null` (when `praise` present; validator enforces strict match with `praise in signals`)
       - `reduce_reason`: 11 values (adding `remote_or_model_fit` + priority tie-breaker per Approved Rule 5) | `null` (when `reduce_staff` present)
       - `summary`: ≤25 words (generated only for Tier 2 threads, or on-demand)
     - **Dropped from LLM:** `outcome` (internal data), `stage` (derived from `topic` + `client_context`), `staff_involved` (owned by `staff_mentions.py`).
   - Write **`BRIEF_V3`** incorporating structured point-in-time CRM header context (`[CLIENT_STATUS=... | ACTIVE_SEATS=... | TENURE_MONTHS=...]`) so the LLM never guesses prospect vs. existing client.
   - Update temporary alerting rule `churn_risk()` to include `churn_threat`, `notice_period_dispute`, and `complaint_severity`, and downgrade `reduce_reason == "work_ended"`.
2. **Build `build_training_table.py` → `work/datasets/train_v1.parquet`**
   - One row per thread, combining:
     - **Consistent full-text thread representation** built directly from `message_signals.parquet` ordered by `msg_order.py` + `message_utc()` + `pasted.py` markers + prepended CRM header (`[CLIENT_STATUS=... | ACTIVE_SEATS=...]`). **Never train on stale `batches/` digests.**
     - **Tabular/structural features:** message counts by party (`client`, `cs`, `cs_staff`), last-sender party, client word count, reply-time stats (`p50`, `max`, unanswered client flag), apology counts by type, `complaint_kw` count, `staff_mentions` count, outside-thread follow-up type, and point-in-time `client_context` features (`active_headcount`, `tenure_months`, `headcount_delta_90d`).
     - **v3 labels + loss/eval masks** (`mask_notice_period_dispute`, `mask_v3_new_fields`, `is_fulltext_label`).
     - **Leak-free 3-way split** (`train` 70% / `cal` 15% / `test` 15%, grouped by `client`, plus a `temporal_holdout` flag for the final 2 months of 2026).

---

### Workstream 4: Fix ML Baseline & Build Tier 1 + Tier 2 Prototypes (GPU)

1. **Fix evaluation leakage in `offload_baseline.py`**
   - Fit `TfidfVectorizer` strictly on `train` (currently line 46 fits on all threads before splitting).
   - Use the 3-way client-grouped split (`train` / `cal` / `test`): tune recall thresholds and confidence cutoffs on `cal`, report unbiased metrics on `test`.
   - Read from `train_v1.parquet` (not un-enriched `batches/`) and respect label masks (`notice_period_dispute` on `b339+` only).
   - Measure **true Tier 1 clear rate**: share of threads cleared of *all* signals AND above confidence threshold for `topic`/`client_sentiment` (since `outcome` and routine `summary` are dropped, this is now a real LLM-avoidance savings metric).
2. **Build Tier 1 GPU classifier (`train_tier1.py`)**
   - **Step 4a (fast baseline):** Frozen sentence embeddings (e.g., `BAAI/bge-base-en-v1.5` or `intfloat/e5-base-v2`, pooled across full thread + last client msg + last CS msg) + tabular features → LightGBM per target.
   - **Step 4b (primary Tier 1):** Fine-tuned **ModernBERT-base/large** (up to 8,192 tokens—no 512-token truncation) with multi-task heads (softmax for `topic`, `subtopic`, `client_sentiment`, `nature`; masked BCE for multi-label signals) + a LightGBM meta-layer combining ModernBERT probabilities with tabular CRM/email features.
   - Calibrate probabilities (temperature scaling / isotonic regression on `cal`) and evaluate against both `test` (vs. Sonnet) and the human validation set.
3. **Build Tier 2 local LLM runner (`local_llm.py`)**
   - OpenAI-compatible async batch client targeting local **vLLM** (and cleanly swappable to any enterprise API later), using `schema_v3.py` for constrained JSON decoding + automatic `evidence_check` retry on non-verbatim quotes.
   - Benchmark zero-shot/few-shot open-weights models (e.g., Qwen2.5/3 14B–32B or Gemma-3-27B depending on VRAM) with `BRIEF_V3` against the human validation set **before** deciding whether LoRA fine-tuning is needed.
4. **Build downstream feature store & alert tables (`build_features.py`)**
   - **`client_month_features.parquet`**: monthly per-client aggregates of signal counts/rates (weighted by `signal_emails` message dates to prevent leakage), sentiment shares, reply-time p50/p90, **email volume & silence-ratio trends** (vs. trailing 90d baseline), `new_contact` champion turnover, `role_on_hold_or_cancelled`, and `staff_mentions` breadth—ready to join to historical `SC Engagement List` disengagements for the predictive churn model and shared across BUs.
   - **`staff_month_features.parquet`**: per-staff mentions, praise (`praise_target`), complaints (`complaint_target`), performance/attendance flags.
   - **`alerts_queue.parquet`**: deduplicated on `(thread_key, mkey, signal)` for daily operational alerting (`complaint_severity == "severe_escalation"`, `churn_threat`, `competitor_or_insourcing`, `escalation_to_management`, `notice_period_dispute`, or overdue unanswered client threads).

---

## Part 2: Once 2021–2025 HubSpot Data Arrives (Blocked Only on Data)

1. Run canonical ingestion (`extract_email.py`) across 2021–2026 → `raw_emails.parquet`.
2. Run cross-year `threads.py` → `signals.py` (with `message_utc`, `pasted`, and historical `SC Engagement List` `client_context.py`) → `catalog.py` (including 2-message threads) → `staff_mentions.py`.
3. Run Tier 1 (ModernBERT + LightGBM) across all 2021–2025 threads (hours on GPU).
4. Run Tier 2 (local vLLM with `BRIEF_V3`) on the ~25–40% flagged/uncertain threads (or 100% if GPU throughput makes a full pass cheap).
5. Hand-validate ~100–120 threads sampled across 2021–2024 in `labeler/` to verify historical accuracy and catch older domain/roster/template drift.
6. Build `client_month_features.parquet` across 2021–2026 and train the **predictive churn model** (LightGBM / survival model predicting 30/60/90-day disengagement from `SC Engagement List` outcomes), retiring the hand-coded `churn_risk()` rule.

---

## Suggested Execution Order for Claude

Execute sequentially, verifying each step before moving on (do not commit until the user asks):
1. **[DONE] Workstream 1.1 & 1.3:** Scored existing 217 manual complaint labels + added provenance columns + froze `labels_v1.parquet`. *(Follow-ups done 2026-12-15: cp applied in `merge` with 26 of 85 praise additions overridden after a spot-check, `topic_2 != topic` enforced, praise_target invariant checked in `merge`. Step 1.2: `validate.py` rebuilt for v3 (draws from `train_v1` cal+test clients: rare positives, exit_proxy, common positives, hard negatives, random; weighted scoring) and the labeller form moved to v3 fields; the workbook itself is generated once `train_v1.parquet` exists, then filled by hand.)*
2. **[DONE 2026-12-15, see HANDOFF.md] Workstream 2.2, 2.3, 2.4:** Stable `thread_key`, 2-message thread fix, `client_context.py` (check date coverage of `SC Engagement List2026-11-15 09_48_04.xlsx` + any older files), and `signals.py` UTC/pasted rebuild.
3. **[CODE DONE 2026-12-15, see HANDOFF.md; first `train_v1.parquet` build running] Workstream 3.1 & 3.2:** `schema_v3.py` (implementing all 10 Approved Schema v3 Taxonomy Rules above), `BRIEF_V3`, and `build_training_table.py` (`train_v1.parquet` with all required regime masks).
4. **[LEAK FIX DONE 2026-12-15, NOT RUN: user said no training for now] Workstream 4.1:** Fix `offload_baseline.py` leakage and establish honest Tier 1 baseline numbers.
5. **[ON HOLD: user said skip training for now] Workstream 4.2 & 4.3:** Train ModernBERT + LightGBM Tier 1 on GPU and benchmark local vLLM Tier 2 against the human validation set (ask user for GPU VRAM specs before picking the exact Tier 2 model size).
6. **Workstream 2.1 & 4.4:** Canonical `raw_emails.parquet` adapter + `build_features.py` (multi-BU feature store + alert queue).
