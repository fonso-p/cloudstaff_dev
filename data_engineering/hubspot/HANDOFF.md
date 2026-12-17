# Handoff: HubSpot Email Analysis (Start Here)

*Updated 2026-12-17. Lean codebase & environment reference for any new session.*

- **Active roadmap, Schema v3 rules, and checklist:** read **[`PLAN.md`](PLAN.md)** first.
- **Data dictionary (`labels.parquet`):** [`LABEL_CATALOG.md`](LABEL_CATALOG.md).
- **2026 LLM run archive & wave log:** [`FULL_RUN.md`](FULL_RUN.md).
- **HubSpot SQL database (replaces the Excel export; backfill from 2021):** [`DB_BACKFILL_PLAN.md`](DB_BACKFILL_PLAN.md). Ask the user before running any query against it.
- **Sub-tools:** [`models/README.md`](models/README.md) (ML training table & Tier 1/2 model scripts), [`explorer/README.md`](explorer/README.md) (Client Thread Explorer HTML), [`labeler/README.md`](labeler/README.md) (local hand-labelling web app).
- **Broader repo context:** `data_engineering/CATALOG.md` (HubSpot section).

---

## Top Priority: Open Items (2026-12-17)

**Items 1 & 2 applied and restaged (2026-12-17).** Unlabelled queues (`g111–g211`, 101 batches / 733 threads, and `s01–s35`, 35 batches / 2,070 threads) are restaged on the tightened `brief_v3.md` and fixed sender labels, so waves can resume.

**Where labelling stands:** group1 full-text relabel done through g110 (110/211 batches). g091–g110 (150 threads) are on brief v3 (`schema_version` v3.0 in `labels.parquet`), of which **128 threads** (all 20 batches: 19 `severe_escalation` + 124 with flipped `party`, 15 overlap) were affected by Items 1–2 and should be relabelled. Left: g111–g211 (101 batches) and short_two_way s01–s35 (35 batches, 2,070 threads), all restaged on updated brief v3. Queues and commands: [`FULL_RUN.md`](FULL_RUN.md) "Run the next wave".

### 1. [DONE 2026-12-17] Tighten the `complaint_severity` rubric (`schema_v3.py` `COMPLAINT_SEVERITY` + `brief_v3`)

- **Applied:** tightened `COMPLAINT_SEVERITY` and added examples per side in `schema_v3.py` (`brief_v3`):
  - `severe_escalation`: management/director escalation; explicit compensation demand for a failure or disputed charge (excluding polite inquiries about routine credits/proration); account/contract/hiring threat; or chasing the same issue at least twice (3+ client messages) with no real answer in between, or chasing for weeks/months.
  - `routine_friction`: one or two answered follow-ups, frustrated wording alone, issue fixed after normal back-and-forth, past problem mentioned in passing, polite credit/proration inquiry, prospect negotiating terms, or urgency alone.
- **Restaged:** `fulltext.py restage --kind group1` (101 batches) and `--kind short` (35 batches).

### 2. [DONE 2026-12-17] Fix sender labels on messages with no recorded sender (`signals.py`)

- **Applied in `signals.py` only** (keeping `threads.py` untouched so `mkey`, `thread_id`, and `thread_keys.parquet` stay 100% stable):
  - Added `_infer_nosender_party()` for `from_email.isna()` messages: (1) Outlook external-sender banner (`don't often get email from <addr>`) resolved via `dmap`/roster (recovered **3,400** exact `client` messages); (2) exact sign-off email matching (`cs_staff` > thread `client` > Cloudstaff signature, stripping inline `@-mentions` and URLs); (3) known thread `cs_staff` / `client` full name in the last 10 non-empty lines; (4) fixed the dead `side == "external?"` → `client?` rule in client threads (**18,584** `client?`, up from 0; **2,019** no-sender `cs_staff` prevented from polluting `client?`).
- **Pipeline rebuilt & restaged:** `signals.py`, `catalog.py` (`worthwhile` 18,551, `short_two_way` 4,131), `followup.py` (2,345 unanswered), `client_context.py` (19,907 causal), `staff_mentions.py` (140,663 matches), and `fulltext.py restage` for both `group1` and `short`.
- **Remaining follow-ups from Items 1–2:**
  - **Relabel affected `g091–g110` rows:** 128 of 150 threads (19 `severe_escalation`, 124 with `party` flips / 493 flipped messages, 15 overlap; spans `g091–g110`).
  - **Separate, smaller case (unmatched domains):** 48 unmatched domains in 49 threads (e.g. th 114355, client CEO on `group48.com.au` vs `vimwood.com.au`). Confirm via `confirm_shortcode` in `Hubspot gaps readout.xlsx` (`FULL_RUN.md` "When the user confirms unmatched domains").

### 3. `train_v1` & `work/features/` rebuild (pending)

- **Status:** `labels_v1` was re-frozen 2026-12-16 (665 of 1,548 group1 relabelled). The `train_v1` rebuild (`models/build_training_table.py --force`) has not completed:
  - the first run exited with code 4 and no traceback during "building full texts";
  - a re-run on 2026-12-17 was still in that step at handoff.
  - `train_v1.parquet` is still the 2026-12-16 10:03 build.
- **Next step:** after relabelling the affected `g091–g110` rows (and merging/re-freezing `labels_v1`), rebuild `train_v1.parquet` with `-X faulthandler` (recording exit code / checking memory if it dies again) and rebuild `work/features/` (`build_features.py`).

### 4. HubSpot SQL database backfill (planned, not started)

- **Plan:** [`DB_BACKFILL_PLAN.md`](DB_BACKFILL_PLAN.md).
- **Done 2026-12-17:** schema checks; the Sep 2026 pilot pull, which found 99.6–100% of Excel records in the database; and an Excel-row → `EngagementId` mapping test (99.3% of labelled threads with Sep rows map fully).
- **Not started:** full pulls (about 5.5 h for 2026, about 23 h for 2021–25), label carry-over, and the pipeline rebuild on database data.
- **Waiting on the user:** the open questions in plan §7, and approval before any query.
- **Code location:** the extractor (`src/cloudstaff_dev/hubspot_db/`) is committed on branch `hubspot-db-icp-catalog` (commit 6480ed4). It is not on this branch yet.

---

## Current State Snapshot (2026-12-16)

- **2026 LLM run complete:** All 443 batches (19,907 threads, 0 invalid), `cp` full-text backfill complete (with 26 of 85 `cp_praise` additions overridden after spot-check), `group1` full-text relabels logged through `g110` (110/211 batches; g091+ on brief v3; `labels_v1.parquet` re-frozen 2026-12-16 at 665/1,548). See "Top Priority" above.
- **P0 Audit Fixes Done (2026-12-16):**
  - **Strictly causal `client_context.py`:** Default `causal=True` removes future engagement lookahead (`prospect_at_time` / `boomerang_inactive` / `days_to_first_start`; `--retrospective` opt-in for offline cohorts). Rebuilt causal `client_context.parquet`, `train_v1.parquet` (0 `FIRST_STAFF_START_IN_DAYS` headers, 0 lookahead columns), `work/features/*` (also filtering `competitor_or_insourcing` / `churn_threat` alerts to `existing_client`), and `Thread labels - validation sample.xlsx` (`test`-split threads ordered first).
  - **Exact-UTC `pos == 0` fix (`threads.py` + `signals.py`):** Preserves `sent_is_utc=True` from `raw_emails.parquet` through `utc_by_mkey()` for 2021–2025 CSV/API backfill.
  - **Validation & Labeler hardening (`validate.py`, `labeler/datasets.py`, `labeler/app.html`):** Added `--split test`, `--preds <parquet|jsonl>`, `mask_competitor_or_insourcing` enforcement, topic-filtered `subtopic` options (`options_by`), and removed duplicate `"other"`.
  - **Joint routing & conformal audit (`models/audit_routing.py`):** Quantified true joint Tier 1 clearance on R2 `test` (`any_client_friction ∪ reduce_staff` clears **50.7%** @ 95.7% friction / 97.8% reduce recall; naive union of all 14 per-signal screens clears only **8.7–14.5%** — motivating either a direct `any_signal` head or scoped Policy B routing).
- **Plan progress (see `PLAN.md` §4 for details):**
  - **Done (code & 2026 outputs):** Steps 1–4, 5 (Option 4a CPU + `audit_routing.py`), and 6 complete on 2026 data; P0 audit fixes (strictly causal CRM, exact-UTC `pos==0`, labeler/validate hardening) applied and verified.
  - **On hold (GPU):** Step 5.1 (`models/local_llm.py` vLLM Tier 2 + clean v3 teacher relabel) & Step 5.2 (Tier 1 v3 retrain / optional ModernBERT-8k) until WS 1.2 human validation labels and GPU specs are ready.
  - **Next work:** Step 5.0 (hand-label `Thread labels - validation sample.xlsx` in `labeler/` — `test`-split rows are first, then `validate.py score --split test` — and re-verify CPU Model 2 on causal `train_v1.parquet` with split-conformal/Wilson cutoffs) → Step 5.1/5.2 (GPU) → Step 7 (Uber MES production readiness: `predict_tier1.py`, `mes_check.py`, shadow runner). Downstream predictive churn modeling is currently out of scope.
- **Git:** Active branch `ub-reason-llm-spotchecks` (latest commit `e214146`, with 2026-12-16 P0 fixes uncommitted). Commit only when the user asks, and **never commit data outputs**.

---

## Sources (OneDrive: `Desktop/Projects/Churn Analysis/Data Engineering/`)

| File | What |
|---|---|
| `Hubspot 2026.xlsx` | 811 MB, 3.2 GB shared strings. Tabs: `data email` (370k rows), `data call`, `data task`, `data meeting`. **Never open with openpyxl/pandas**; use `extract_email.py` / `extract_other.py`. Known data issues: no text 1–15 Sep 2026 (19,177 rows), 32,655 literal `(blank)` bodies, 32,767-char Excel cap, date-only timestamps on HubSpot rows. |
| `Data superset/MS_Client_details.csv` | MyStaff client list (2,947 clients): website, AM, timezone, staff counts. |
| `SC Engagement List2026-11-15 09_48_04.xlsx` | **Cumulative** placement history back to 2014 (31,331 engagements; 21,271 external across 2,394 clients). Used by `client_context.py` and `staff_mentions.py`. |
| `StaffCentral 09142026.xlsx` | Offshore staff roster (`Customer Issued Email`, `Username`, `CSID`); cached to `work/pipeline/staff_roster.parquet`. |

---

## Scripts (`data_engineering/hubspot/`, run with `.venv/Scripts/python.exe` from repo root)

| Script | Purpose / Output |
|---|---|
| `ingest_schema.py` / `extract_email.py` / `extract_other.py` | Canonical `raw_emails.parquet` schema + CSV/JSONL/legacy adapters + validator; stream one or many HubSpot `.xlsx` exports → `raw_emails.parquet` (or legacy `email.parquet`/`email_body.parquet`) and `other/{call,task,meeting}.parquet`. |
| `threads.py` + `thread_key.py` | Split quoted replies from `--raw raw_emails.parquet` (or legacy `--meta`/`--body`), dedupe (`mkey`), union-find threads (`messages.parquet`, `copies.parquet`, `thread_rows.parquet`, `thread_keys.parquet`). `thread_key.py map` bridges thread IDs across rebuilds. |
| `signals.py` + `clients.py` + `pasted.py` | Client domain matching (with `unmatched_domains` overrides), `cs_staff` tagging, pasted-Cloudstaff removal, DST-aware `message_utc()`, reply pairs (`responses.parquet`), apologies, complaint keyword net. |
| `msg_order.py` | Topological reply-link message ordering (with UTC tie-breaking). |
| `timeline.py` / `catalog.py` / `followup.py` | Client activity timelines; subject-rule topics + `worthwhile` (17,710) + `short_two_way` (2,070); outside-thread follow-up notes (`unanswered.parquet`, 2,197). |
| `client_context.py` | Strictly causal point-in-time `active_headcount`, `client_status_pit` (`existing_client`/`former_client`/`not_yet_staffed`/`unmatched`; `--retrospective` for offline cohorts), tenure, 90d/180d seat deltas, and ±30d staff pools from cumulative `SC Engagement List`. |
| `staff_mentions.py` | Deterministic email/thread → placed staff linking (`work/pipeline/staff_mentions/`); `--score` scores validation workbook. |
| `complaints.py` / `complaint_emails.py` | Legacy single-email complaint net + LLM pass (`work/complaints_llm/`); `score --human --run --write` scores against manual labels. |
| `scrub.py` | PII scrubber (used on waves 1–12). **Audit warning:** leaks customer names/addresses/surnames on 72/100 threads; do not rely on it for external APIs. |
| `thread_sample.py` / `full_run.py` / `fulltext.py` / `evidence_check.py` | 2026 LLM run staging, wave management, `cp`/`group1` full-text backfills, quote verification, `merge`, and `freeze`. |
| `schema_v3.py` / `models/build_training_table.py` | Locked Schema v3 Pydantic/vLLM definitions, `BRIEF_V3`, v2→v3 mapper, and `train_v1.parquet` builder. |
| `models/offload_baseline.py` / `models/train_tier1.py` / `models/audit_routing.py` | Model 1 (TF-IDF + Logistic baseline), Model 2 (full-context speaker-aware OOF stacking + LightGBM), and joint routing / split-conformal calibration audit. |
| `build_features.py` | Builds Multi-BU feature store (`client_month_features.parquet`, `staff_month_features.parquet`) and deduplicated `alerts_queue.parquet` in `work/features/`. |
| `validate.py` | v3 stratified human thread validation workbook + weighted scorer. |
| `gaps.py` / `export.py` / `explorer/prep_explorer.py` | Gaps & unmatched-domains workbook, Excel summary export, and offline Client Thread Explorer HTML. |

---

## Durable OneDrive Outputs (`Data Engineering/Hubspot email analysis/`)

- `work/pipeline/`: Rebuilt 2026-12-15 (`raw_emails.parquet` canonical 369,938 rows, `email*.parquet`, `other/`, `threads/` incl. `thread_keys.parquet`, `signals/` with DST UTC + `pasted`, `timeline/`, `catalog/` with `short_two_way`, `staff_mentions/`, `staff_roster.parquet`). Pre-rebuild backups in `signals_before_2026-12-15/` and `catalog_before_2026-12-15/`.
- `work/full_run/`: Complete 2026 LLM run (`batches/`, `scrubbed/`, `original/`, `out/`, `reasons/`, `praise/`, `fulltext/` incl. `cp_overrides.json`, `labels.parquet`, `signal_messages.parquet`, `client_context.parquet`).
- `work/datasets/`: Frozen `labels_v1.parquet` + manifest; built `train_v1.parquet` (19,907 rows) + `train_v1.manifest.json`.
- `work/features/`: Multi-BU feature store & alerts (`client_month_features.parquet` 13,402 rows, `staff_month_features.parquet` 22,569 rows, `alerts_queue.parquet` 816 rows, `features.manifest.json`).
- `work/validation/`: `complaints_scored.parquet`, `cp_praise_spotcheck.csv`, `audit_scrubbed_100.parquet`, `audit_taxonomy_100.parquet`, `audit_manual_complaints_20.parquet`, `Audit - Scrubbed & Taxonomy (220 cases).xlsx`.
- Root folder: `2026-12-07_Client_Thread_Explorer.html` (confidential, never upload), `Hubspot gaps readout.xlsx`, `Thread labels - validation sample.xlsx` (v3 blind workbook, 366 threads ready to label), `Client complaints - validation sample.xlsx` (217/217 done), `Staff mentions - validation sample.xlsx` (17/238 done), `labels/` (labeller source of truth).

---

## Gotchas

- **Windows + Git Bash heredocs:** Patching Python via heredocs previously turned `\b` into backspace (`\x08`). Use file-edit tools for regexes and verify no `\x08` bytes.
- **Console encoding:** Set `PYTHONIOENCODING=utf-8` when printing email text.
- **Agent output hygiene:** Check `out/` for stray `*_part*.jsonl` files; PowerShell 5.1 can write UTF-8 BOMs (readers should use `utf-8-sig`).
- **StaffCentral `Customer Issued Email`:** Occasionally contains a client manager or shared mailbox; `scrub.py:client_issued_staff()` keeps only unique addresses whose local part carries the staffer's own name/username (3,301 kept, 247 dropped).
- **Thread ID stability:** `thread_id` changes on re-exports; always join durable artifacts on `thread_key` / `mkey` (`thread_key.py map`).
- **`labels.parquet` freshness:** Updates only when `thread_sample.py merge` runs (and `labels_v1.parquet` only when `freeze` runs).
- **Confidentiality:** Never commit data outputs, never upload HTML explorers, and never send unscrubbed client data to unapproved external APIs.
