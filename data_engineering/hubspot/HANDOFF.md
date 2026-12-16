# Handoff: HubSpot Email Analysis (Start Here)

*Updated 2026-12-15. Lean codebase & environment reference for any new session.*

- **Active roadmap, Schema v3 rules, and checklist:** read **[`PLAN.md`](PLAN.md)** first.
- **Data dictionary (`labels.parquet`):** [`LABEL_CATALOG.md`](LABEL_CATALOG.md).
- **2026 LLM run archive & wave log:** [`FULL_RUN.md`](FULL_RUN.md).
- **Sub-tools:** [`models/README.md`](models/README.md) (ML training table & Tier 1/2 model scripts), [`explorer/README.md`](explorer/README.md) (Client Thread Explorer HTML), [`labeler/README.md`](labeler/README.md) (local hand-labelling web app).
- **Broader repo context:** `data_engineering/CATALOG.md` (HubSpot section).

---

## Current State Snapshot (2026-12-15)

- **2026 LLM run complete:** All 443 batches (19,907 threads, 0 invalid), `cp` full-text backfill complete (with 26 of 85 `cp_praise` additions overridden after spot-check), `group1` full-text relabels at 505/1,548 (`g001–g070`). Frozen as `work/datasets/labels_v1.parquet`.
- **Plan progress (see `PLAN.md` §4 for details):**
  - **Done (code & 2026 outputs):** Step 1 (human complaint scoring, provenance, `labels_v1`, `cp` overlay, `topic_2 != topic`, and v3 validation workbook `Thread labels - validation sample.xlsx` with 366 threads), Step 2 (`thread_key.py`, `catalog.py` `short_two_way`, `signals.py` DST-aware UTC + `pasted.py` rebuild, `client_context.py`), Step 3 (`schema_v3.py`, `models/build_training_table.py` → `work/datasets/train_v1.parquet` with 19,907 rows), Step 4 (`models/offload_baseline.py` leak-free CPU run: `topic` 78.7%, `any_client_friction` AUC 0.925, clears 48.8% @ 94.7% recall), Step 5 Option 4a (`models/train_tier1.py` 3-round full-context LightGBM on CPU: R3 `topic` **84.4%**, `subtopic` **72.6%** [R2 73.2%], `nature` **86.5%**, `client_sentiment` **69.5%**, mean signal AUC **0.9438**, `any_client_friction` AUC **0.942** / temporal holdout **0.9509**, clears **54.9%** @ 95.4% recall), Step 6 (`ingest_schema.py` + multi-file `extract_email.py` + `threads.py --raw` → `work/pipeline/raw_emails.parquet`; `build_features.py` → `work/features/{client_month_features,staff_month_features,alerts_queue}.parquet`).
  - **On hold (GPU):** Step 5 Option 4b (ModernBERT-8k fine-tuning) & WS 4.3 (`local_llm.py` vLLM Tier 2) until GPU specs/run approval.
  - **Next work:** Hand-label `Thread labels - validation sample.xlsx` in `labeler/` (then `validate.py score`); move to GPU Tier 1 (ModernBERT-8k) / Tier 2 (vLLM) when ready; optionally commit 2026-12-15 code changes.
- **Git:** All 2026-12-15 changes are **uncommitted** on branch `ub-reason-llm-spotchecks` (last commit `2f1fe90`). Commit only when the user asks, and **never commit data outputs**.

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
| `client_context.py` | Point-in-time `active_headcount`, `client_status_pit` (incl. `boomerang_inactive`), tenure, 90d/180d seat deltas, and ±30d staff pools from cumulative `SC Engagement List`. |
| `staff_mentions.py` | Deterministic email/thread → placed staff linking (`work/pipeline/staff_mentions/`); `--score` scores validation workbook. |
| `complaints.py` / `complaint_emails.py` | Legacy single-email complaint net + LLM pass (`work/complaints_llm/`); `score --human --run --write` scores against manual labels. |
| `scrub.py` | PII scrubber (used on waves 1–12). **Audit warning:** leaks customer names/addresses/surnames on 72/100 threads; do not rely on it for external APIs. |
| `thread_sample.py` / `full_run.py` / `fulltext.py` / `evidence_check.py` | 2026 LLM run staging, wave management, `cp`/`group1` full-text backfills, quote verification, `merge`, and `freeze`. |
| `schema_v3.py` / `models/build_training_table.py` | Locked Schema v3 Pydantic/vLLM definitions, `BRIEF_V3`, v2→v3 mapper, and `train_v1.parquet` builder. |
| `models/offload_baseline.py` / `models/train_tier1.py` | Model 1 (leak-free TF-IDF + Logistic baseline) and Model 2 (frozen `bge-small` embeddings + tabular `f_*` → LightGBM). |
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
