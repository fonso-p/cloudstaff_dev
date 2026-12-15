# Handoff: HubSpot email analysis (as of 2026-12-15)

This file is for a new Claude session continuing this work. Read it first, then `CLAUDE_HANDOFF_PLAN.md` (the active engineering plan for 2026 hardening, Schema v3, 2021–2025 backfill, and GPU-first production ML), `ML_TRANSITION_PLAN.md`, and `data_engineering/CATALOG.md` (the Hubspot section). The memory note `hubspot-email-tab` covers the same ground in short form.

## Strategic update (2026-12-15)

- **Next phase plan ready:** `CLAUDE_HANDOFF_PLAN.md` and the updated `ML_TRANSITION_PLAN.md` reflect user decisions on 2026-12-15:
  - 2021–2025 will come from HubSpot (early 2026 likely HubSpot, may change later) → decouple ingestion via a canonical `raw_emails.parquet` schema and stable `thread_key`.
  - **Ready GPU available** (Claude Teams fine; external API undecided) → shift to a GPU-first two-tier architecture: Tier 1 **ModernBERT + LightGBM** clearing routine threads, Tier 2 **local vLLM** with constrained JSON on flagged/uncertain threads, Claude Teams for QA audits.
  - Short-term targets are **predictive churn modeling** + **operational alerts**, structured as a **multi-BU feature store**.
  - **Drop `outcome` from the LLM** (derive from internal systems); add `churn_threat`, `complaint_target`, `complaint_severity`; fix the 2-message two-way thread blind spot in `catalog.py`/`followup.py`; use historical **SC Engagement Lists** for point-in-time `client_status`, headcount, tenure, and staff pools; fix evaluation leakage in `offload_baseline.py`.
  - Check & score the ~200 existing human-labeled threads before adding rare-signal & hard-negative validation samples.

## Plan progress (CLAUDE_HANDOFF_PLAN.md execution order)

- **Step 1 (WS 1.1 + 1.3), done 2026-12-15, not committed.** See the FULL_RUN.md log row of that date for the numbers.
  - The "~200 human-labelled threads" are really the 217 hand-labelled **complaint messages** (`Client complaints - validation sample.xlsx`, all done). Staff mentions: 17 of 238 done (all in the `ambiguous` stratum, so name-link precision is still unmeasured). `Thread labels - validation sample.xlsx` was never built, so there are **0 human thread labels**. WS 1.2 has to start that workbook, not append to it.
  - `complaints.py score --human ... --run <full_run> --write <parquet>`: weighted precision / recall, by stratum and writer, target / severity / churn_threat, and the full run's thread labels against the same messages. Output in `work/validation/complaints_scored.parquet`.
  - `staff_mentions.py --work <pipeline> --score`: precision per stratum, weighted by stratum size.
  - `thread_sample.py merge` adds provenance columns. `thread_sample.py freeze` writes `work/datasets/labels_v1.parquet` plus its manifest (snapshot taken with group1 at g070; re-freeze as v2 when group1 is done).
  - For schema v3: the thread run's `complaint` is narrower than the human definition. Staff performance and billing complaints often carry only `staff_performance_issue` / `payment_problem` / `price_or_cost_pushback`. The complaint classifier over-calls `churn_threat` (precision 38%) and severity (rates higher 30% of the time).
  - **User decisions 2026-12-15 (after step 1):**
    - `merge` applies the cp verdicts to `signals` (fulltext_relabel > cp_backfill > main_run): 10 complaint and 59 praise added (evidence from signal_messages.parquet), 25 complaint and 11 praise dropped. 26 of the 85 cp praise additions were overridden after a hand spot-check (`fulltext/cp_overrides.json`; see the FULL_RUN.md log). `validate()` rejects topic_2 == topic (19 records repaired). `merge` stops if praise and praise_target disagree. `labels.parquet` now agrees with `signal_messages.parquet`, except 213 complaint / 33 praise group1 threads not yet relabelled (no per-email rows). `labels_v1` was re-frozen.
    - Go ahead on `labels_v1` without waiting for group1. The training table masks `digest_hid_messages & label_source != "fulltext_relabel"` (1,043 threads) for signal training and eval.
    - For 1.2 and schema v3: build the thread validation workbook from scratch (rare-signal positives + hard negatives). `complaint` is orthogonal to the staff / billing signals, plus a composite `any_client_friction` target for Tier 1. Tighten `churn_threat` to account-level exit risk (the false positives in `complaints_scored.parquet` are negatives). `complaint_severity` becomes a rubric binary: routine_friction vs severe_escalation.
- **Step 2 (WS 2.2, 2.3, 2.4), done 2026-12-15, not committed.**
  - **thread_key (`thread_key.py`, written by `threads.py` to `threads/thread_keys.parquet`):** "t" + sha256 of the thread's smallest link node (`mkey|normalised subject`; an mkey alone can sit in two threads with different subjects). 140,878 threads keyed on content and all 19,907 labelled ones; 23,730 short/template-only threads fall back to a row-based key (not stable across exports). `thread_key.py map --old --new [--rows-match]` maps old thread_id to new: same key, then mkey, then the mkey's text hash (the sender part changes when more data surrounds a newest message), then rows (same export only). Self-map 100%; a 2-row-group partial rebuild maps 100% / 98.7% (text stage) right.
  - **2-message threads (`catalog.py`):** `worthwhile` unchanged (17,710). New `short_two_way` (exactly 2 messages, both sides, client 10+ words or complaint keyword / apology): 2,070 threads, 452 clients; `useful` = either; tier "two (2)". Not labelled yet: `thread_sample.py prep --all --append --short-two-way` stages them as `run_group = short_two_way`. followup.py not extended (optional in the plan).
  - **signals.py rebuilt** (old output in `pipeline/signals_before_2026-12-15/`, catalog in `catalog_before_2026-12-15/`; `unanswered.parquet` carried over unchanged). Pasted Cloudstaff emails dropped from `own` (146 messages, 31,632 chars; complaint_kw 3,851 → 3,840). `message_signals` gains `sent_utc`, `utc_approx`. **message_utc now learns each quoter's zone with daylight saving** (`CANDIDATE_ZONES`; 3,511 quoters) where it fits as well as a fixed offset: the fixed offset made reply pairs worse than the old Manila rule (plausible 93.3% vs 94.6% on the same pairs). Reply pairs use each copy's own UTC time: 51,115 pairs (was 42,579), plausible 94.9% on the common pairs; median reply 3.42 h → 2.76 h, within 4 h 51.8% → 55.6% (exact/learned only: 2.07 h, 61.1%). The labeller's thread view and future wave staging pick up the zone change through `message_utc`.
  - **client_context.py:** point-in-time context from the SC Engagement List, which is cumulative (31,331 engagements, starts from 2014, 2,000–3,800 disengagements a year), so no older lists are needed. Cleaning as in the seat-churn notebook (21,271 external engagements, 2,394 clients). Per (client, date): active_headcount, client_status_pit (adds `boomerang_inactive`), tenure_months, days_to_first_start, months_since_last_end, headcount_delta_90d/180d, spells, capped_at_export; `staff_pool()` for ±30-day staff. `client_context.py threads` → `full_run/client_context.parquet`. Agrees with the MyStaff `client_status` on 99.5%; the differences are 56 boomerang clients MyStaff calls existing and 37 MyStaff prospects that have no external engagement. 87% of "prospects" have staff start within 90 days (median 27 days): mostly signed clients still recruiting. `labels.parquet` keeps the MyStaff `client_status`; the training table joins client_context.
- **Step 3 (WS 3.1, 3.2) + 1.2 + 4.1 code, 2026-12-15.**
  - **`schema_v3.py`:** the 10 locked rules plus polite thanks vs real praise. Pydantic models: Tier1Labels, Tier2Labels, FullLabels (speaker checks need the message parties). `json_schema(kind)` is for vLLM guided_json. `brief_v3(mode)` is BRIEF_V3. `from_v2` maps v2 labels and masks what v2 never asked. Also `crm_header`, `any_client_friction`, `churn_risk_v3`. `check-v2`: every v2 subtopic maps; all 19,907 mapped rows pass Tier 1 validation; any_client_friction 25.0%.
  - **`build_training_table.py`** → `work/datasets/train_v1.parquet` + manifest:
    - full text rebuilt from message_signals (`fulltext.build_texts`; no `batches/` digests) with the CRM header on top;
    - `f_*` tabular features, `y_*` v3 labels, `mask_*` regime masks, `is_fulltext_label`;
    - client-hash split 70/15/15 (train/cal/test), `temporal_holdout` = last message from 2026-09-15.
    - First build started 2026-12-15; check its manifest.
  - **`validate.py` rewritten for v3:**
    - `sample` draws from train_v1 cal+test clients with signals not masked;
    - pools: rare positives, exit_proxy, common positives, three kinds of hard negatives, random;
    - each row stores its pool and weight;
    - `score` reports weighted P/R. `labeler/datasets.py` "Thread labels" uses the v3 fields.
    - Workbook not built yet: run `python validate.py sample` once train_v1 exists.
  - **`offload_baseline.py` made leak-free:**
    - reads train_v1 and fits TF-IDF on train only;
    - picks cutoffs on cal and reports on test;
    - respects the masks.
    - Not run: the user said no training for now; this covers Step 5 too.

## Where things stand (2026-12-07 to 2026-12-15)

- **Full LLM labelling run:** All 443 batches done (19,907 threads), 0 invalid: main run complete 2026-12-14 (wave 45, b434–b442). From b369 `wave` orders messages by reply links (who quoted whom) before UTC times (`msg_order.py`; FULL_RUN.md 2026-12-11). From b369 the brief (v2.3) also asks `signal_emails` (for every signal, every message that shows it). Full-text backfills: cp (c01–c50, complaint/praise and their emails for 1,598 threads) is done (2026-12-15); group1 (`fulltext.py` g001–g211, full relabel of 1,548 threads with hidden messages) is running: g001–g070 done 2026-12-15, `merge` overlays passing group1 batches onto labels.parquet (`label_source`); `fulltext.py table` builds `signal_messages.parquet`. See FULL_RUN.md 2026-12-11. From b339 the brief (v2.2) has two more reduce_reason values (resigned_not_replaced, service_or_billing_dissatisfaction), a bare "business reasons" counts as not_stated, a new `notice_period_dispute` signal (not backfilled) and a `praise_target` key (staff / cloudstaff / both). The 676 reduce_staff reasons and the 491 praise targets in b000–b338 were re-checked on original text and applied (2026-12-10); see "Re-checking reduce_reason" in FULL_RUN.md. `labels.parquet` is current (all 19,907 threads, merged 2026-12-15, with `client_status` from MyStaff dates; LABEL_CATALOG.md describes every field). Carry on with `FULL_RUN.md` (runbook and status log). Run more waves only when the user asks.
- **Client Thread Explorer:** rebuilt 2026-12-07 with the LLM labels. A **Show labels** button puts each thread's labels beside the conversation. See `explorer/README.md`.
- **Hand labelling (2026-12-07):** use the HubSpot labeller (`labeler/`, double-click `Label HubSpot data.cmd`; see `labeler/README.md`). It covers the complaints, staff-mention and thread validation samples, the unmatched domains, and `Thread review - Competitor flags.xlsx` (the 9 "worth a look" threads). Labels are kept in OneDrive `Hubspot email analysis/labels/` and copied into each workbook.
- **After the run:** `ML_TRANSITION_PLAN.md` is the plan for moving to ML classifiers, with the LLM kept for the ambiguous labels and rare churn signals. It includes a first baseline on the labels so far.
- **New scripts (2026-12-07):**
  - `evidence_check.py`: are evidence quotes verbatim (`status` doesn't check). Whole run so far: 5,981/5,985.
  - `offload_baseline.py`: the classifier baseline.
  - `complaint_emails.py`: finds the email in each complaint thread where the client complains, from the complaint evidence quote, and links it to the HubSpot email (mkey, xlsx row). All 1,319 complaint threads placed; writes `complaint_emails.parquet` in the run folder (local only).
- `staff_mentions.py` (2026-12-07, no LLM): links placed staff to emails using `SC Engagement List2026-11-15 09_48_04.xlsx` (who was placed with which client, and when).
  - **Candidates:** staff engaged with the thread's client on the message date, give or take 30 days.
  - **Address matches:** the sender or a To/Cc address is the staffer's Cloudstaff or trusted client-issued address.
  - **Name matches,** in the message's own words (before the signature):
    - first name, the nickname from the username (LourdesR → Lourdes), or the handle
    - first name followed by surname, with the surname allowed one typo
    - fuzzy first names only at 8+ letters
  - **Ties:** broken by who takes part in the thread, then by who was engaged on that exact date; otherwise the row is `ambiguous`.
  - **Not linked:**
    - a first name shared with another person in the thread (`participant_clash`)
    - a name right after a sign-off
    - a first name followed by a different surname or initial ("Rosa Diaz" for a Rosa Cruz, "Dana K.")
  - **Flagged:** `client_name_clash` (a client-side sender at that client has the same first name, and the staffer isn't in the thread); `client_contact` (a staffer acting as the client's coordinator, in 20+ threads and at least 20% of the client's threads); `context` = `list` (a message naming 5+ staff).
  - **Results:** 130,749 links, 44,004 thread × staff pairs, 6,009 staff. 31% of the 1,319 complaint emails name a placed staff member.
  - **Precision:** reading a sample, about 27 of 30 body/greeting name links were right. A 238-row hand-check sample (`Staff mentions - validation sample.xlsx`) is not scored yet.
  - **Run:** about 3.5 min. Output goes to `work/pipeline/staff_mentions/`, local only. `--sample-only` rebuilds just the hand-check workbook.
- `pasted.py` (2026-12-08): finds Cloudstaff emails pasted or forwarded inside a non-Cloudstaff sender's message, with no reply header for threads.py to split on. From b279, `full_run.py wave` marks them in the digests and the brief says they aren't the sender's words. `signals.py` drops them from `own` on its next rebuild (not re-run yet), and `staff_mentions.py` drops them now. See the FULL_RUN.md log.
- **UTC times (2026-12-08):** `signals.message_utc()` gives each message a UTC time, using each quoter's time zone learned from the data instead of assuming Manila for all of Cloudstaff. From b279, `full_run.py wave` shows times in UTC ("(approx.)" where the time zone was guessed) and sorts each thread by them. Each message keeps `n`, its index.parquet position. The reply-time figures in `signals.py` still use the old Manila rule; switch them at the next rebuild.
- **Committed and pushed** to branch `ub-reason-llm-spotchecks` (2026-12-08, commit `2f1fe90`): everything above, plus `labeler/`. Commit only when the user asks.

The rest of this file is the background up to 2026-12-03. Where it conflicts with the above or with `FULL_RUN.md`, those are newer.

## Goal

The data is the HubSpot 2026 export of logged emails, calls, meetings and tasks. The aim is to turn it into client-level signals for the churn work:
- client complaints, and how and how fast Cloudstaff responded
- apologies
- reply times
- what each thread is about
- growth and shrink signals (clients adding or cutting staff)

The user works in Data & Analytics at Cloudstaff. They care about honest accuracy numbers, plain-English outputs, and not sending personal data to an LLM unscrubbed.

## Sources (OneDrive, `Desktop/Projects/Churn Analysis/Data Engineering/`)

| File | What |
|---|---|
| `Hubspot 2026.xlsx` | 811 MB, with 3.2 GB of shared strings. Tabs: data email (370k rows), data call, data task, data meeting. Never open it with openpyxl or pandas; use the extractors. |
| `Data superset/MS_Client_details.csv` | The MyStaff client list (2,947 clients): website, account manager, timezone, staff counts. |

## Pipeline (`data_engineering/hubspot/`, run with `.venv/Scripts/python.exe` from the repo root)

Outputs go to a scratch folder `<work>`. A full rebuild of steps 1–6 takes about 15 minutes.

| # | Script | Output (in `<work>`) | Notes |
|---|---|---|---|
| 1 | `extract_email.py --out <work>/email.parquet` | `email.parquet`, `email_body.parquet` | Streams the xlsx in about 50 s |
| 2 | `extract_other.py --out-dir <work>/other` | `call/task/meeting.parquet` | |
| 3 | `threads.py --meta ... --body ... --out-dir <work>/threads` | `messages.parquet` (429k unique messages), `copies.parquet`, `thread_rows.parquet` (165k threads) | Splits quoted headers. Template messages are not used to link threads, and linked emails must share a subject. Takes about 7 min |
| 4 | `signals.py --threads <work>/threads --out-dir <work>/signals` | `message_signals.parquet`, `responses.parquet`, `thread_summary.parquet` | Client per thread (via `clients.py`), timezone-corrected reply pairs, apology types, complaint keyword net |
| 5 | `timeline.py build --signals ... --threads ... --other ... --out <work>/timeline` | `client_timeline.parquet`, `activities_linked.parquet` | Calls, meetings and tasks linked to clients by JR number, person name or client name |
| 6 | `catalog.py --signals ... --threads ... --out <work>/catalog` | `thread_catalog.parquet` | Subject-rule topic and the `worthwhile` flag |
| 7 | `complaints.py prep / merge / sample / score` | `<work>/cmp/` | LLM complaint classification by in-session agents (see below) |
| 8 | `scrub.py --threads ... --signals ... --batches <in> --out <out> [--check]` | scrubbed JSONL and `people.parquet` | **Run on every batch before any LLM sees it** (user decision, 2026-12-03) |
| 9 | `thread_sample.py prep / merge / compare` | `<work>/tsample/` | LLM reading of whole threads, plus model-vs-model comparison |
| 10 | `explorer/prep_explorer.py` + skill `cs-dashboard` build | `Client Thread Explorer` HTML | See `explorer/README.md` |
| 11 | `export.py` | `Hubspot email analysis.xlsx` | Review workbook |

Thread ids and message keys come out the same when steps 1–6 are re-run on the same xlsx. A new export will give different ids, so join on `mkey` and the message text, not on thread_id.

## Durable outputs (OneDrive `Data Engineering/Hubspot email analysis/`)

- `2026-12-07_Client_Thread_Explorer.html`: offline HTML page (32 MB, contains client emails and staff names, confidential: keep on OneDrive, never publish or upload). Has the LLM labels for 10,305 threads. Older builds (`2026-12-02_…`, 17 MB) are superseded.
- `Hubspot email analysis.xlsx`: complaints, client summary, useful threads, topics, unmatched domains, timeline sample.
- `Client complaints - validation sample.xlsx`: 217 rows for the user to hand-label (**not done yet**).
- `Thread sample - LLM labels.xlsx`: the 434-thread sample with Sonnet labels and summaries.
- `work/complaints_llm/`: complaint candidates and LLM outputs (`out/`), the blind judge (`judge/`), merged `complaints.parquet`.
- `work/thread_sample/`: thread sample with Sonnet labels (`out/`), Haiku labels (`out_haiku/`) and Haiku-on-scrubbed labels (`out_haiku_scrubbed/`, batches b00–b01 only).

- `work/pipeline/`: steps 1–6 rebuilt on 2026-12-03 (`email*.parquet`, `other/`, `threads/`, `signals/`, `timeline/`, `catalog/`), plus `staff_roster.parquet` (StaffCentral cache used by `scrub.py`). Use this as `<work>`; no need to rebuild unless the xlsx changes.
- `work/tsample_v2/`: brief v2. `all/` = the 434-thread sample as v2 batches, scrubbed (`scrubbed/`) and scrubbed with the previous scrubber (`scrubbed_old/`, for comparison). The top level holds the 91 re-test threads (`retest_ids.txt`), scrubbed, with Sonnet (`out_sonnet/`) and Haiku (`out_haiku/`) labels.

## Results so far

- **Data issues**:
  - no email text for 1–15 Sept 2026 (19,177 rows)
  - 32,655 bodies are literally "(blank)"
  - bodies capped at Excel's 32,767 characters
  - dates only on the HubSpot rows; times come from the quoted headers
- **Client matching**: 81% of external messages and 872 of 1,362 active clients. The `prefix` tier is lower confidence. The top unmatched domains need the user to confirm shortcodes (`unmatched_domains` sheet).
- **Reply time** (2026, timezone-corrected UTC): median 3.5 h, mean 25 h, 51% within 4 h.
  - Cloudstaff is assumed to be on Manila time, so US accounts may look slow.
  - About 40% of complaint reply times are approximate (≈).
- **Complaints**: keyword net (3,840 candidates), then Sonnet agents: 2,069 confirmed.
  - The blind Opus judge agrees on 95.4%.
  - **Recall is low**: reading whole threads found the keyword net catches only about 40% of complaint threads.
- **Thread sample (434 useful threads, Sonnet)**:
  - Subject-rule topics are 61% right overall (87–100% where a rule matches). "other" is 96% real topics.
  - Signals as a share of useful threads: add staff 21%, complaint 15%, reduce staff 9%, payment problem 9%.
- **Haiku vs Sonnet** (same 434): topic 90%, complaint recall 87%, add-staff recall only 51%. Token use is about the same as Sonnet when run as in-session agents.
- **Scrubbing**:
  - No emails, links or phones left. spaCy-detected names fall from 5,729 to about 400.
  - Labels on scrubbed text agree with Sonnet as well as labels on the original did (110 threads).

## Decisions made by the user

- Focus on **client** complaints (not staff or candidates).
- Response time, apologies, and calls/meetings woven into the timeline are all wanted.
- LLM work so far runs through in-session agents (no API key). Each agent gets its own batch file and output path, and outputs are schema-validated by a `merge` step.
- PII must be scrubbed before any agent or API call.
- A cheaper model was tested (Haiku). The user then asked about a production design: an ML classifier plus LLM fallback.

## Open questions and next steps (in the order last discussed)

1. **Scrubber refinements: done 2026-12-03.**
   - A name two different participants share becomes `<PERSON>`; a nickname several staff share becomes `<CS_PERSON>` (two addresses with the same full name count as one person). Before, the pick was arbitrary (set order). On the 434 sample: 450 tokens moved from a specific to a generic tag.
   - Offshore staff writing from a client address are found through StaffCentral and become `<CS_STAFF_n>` (one tag for both of their addresses). The digest's sender label changes from "client" to "Cloudstaff staff". 930 people in the sample corpus; 156 sender labels changed in the sample.
   - Fixed an old leak: `<tel:...%20...>` links kept phone numbers. The leak check now counts them.
   - Leak check after: 0 emails, links or phones; 405 spaCy name mentions left (was about 400), mostly false hits.
   - Outcome dip 73% → 69%: noise. Paired on the 110 threads, 15 vs 11 discordant (McNemar p ≈ 0.56). Haiku agrees with itself on outcome only 73% across the two runs; the swaps are `in_progress` vs `awaiting_*`, which brief v2 now orders explicitly.
   - **Staff party in signals.py (done 2026-12-03):** messages from a checked client-issued staff address (shared `client_issued_staff()` in scrub.py), or with a username-shaped handle in the display name, get party `cs_staff`: 8,126 messages from 451 addresses. They are left out of reply pairs and the complaint net, and quoted times use Manila time. catalog/timeline/thread digest/explorer handle the new value (`--no-roster` restores the old behaviour). Before → after (pre-change copies kept in `work/pipeline/*_before/`):
     - reply pairs 45,074 → 42,579 (2,500 removed, median 12 h, i.e. the slow ones were mostly staff ↔ Cloudstaff); 2026 median reply 3.52 h → 3.33 h, within 4 h 51.4% → 52.1%
     - complaint keyword candidates 3,840 → 3,541
     - worthwhile threads 19,334 → 17,710 (clients covered 971 → 970)
     - **153 of the 2,069 LLM-confirmed complaints were written by staff.** Some are the staff member's own grievance (slow device repair, internet), others are staff in lead roles at the client raising the client's concern. Not removed yet; waiting on the user.
2. **Brief v2: built and re-tested 2026-12-03** (`thread_sample.py`: `BRIEF_V2`, `SUBTOPICS`, `SIGNALS_V2`, `churn_risk()`; `prep --brief v2 --reuse ... --ids ...`).
   - Subtopics for every topic; `add_staff` / `replacement_staff` / `reduce_staff` defined precisely; `churn_risk` is no longer asked for but derived by a rule (high / medium / low / none); outcome uses a fixed order of checks; an evidence quote for every signal.
   - Re-test on the 91 threads where Sonnet and Haiku disagreed under v1 (topic, add-staff, reduce-staff or complaint), both models on scrubbed text, v2 brief. Haiku vs Sonnet agreement, v1 → v2: topic 79% → 89% (main-or-second 81% → 95%), outcome 66% → 81%, add staff 45% → 89%, complaint 79% → 95%, reduce staff 86% → 95%. Derived churn risk agrees 84%.
   - Most of the old add-staff gap was the definition: under v1 Sonnet flagged 50 of the 91; under v2 it flags 17 (5 more became replacement_staff, 30 neither).
   - Haiku's add-staff recall is still the weakest: 10 of Sonnet's 17 (59%). Two misses are plain misses ("we are looking to fill two positions", "3 brand new positions"). The rest are edge cases the brief doesn't settle: staff transferring to Cloudstaff from another provider, quote requests for extra headcount, a new prospect's first role. Using the subtopic as well doesn't help (65% recall, 65% precision).
   - Caveat: 91 threads picked because the models disagreed, so not representative; Sonnet is a reference, not ground truth.
   - User decision (2026-12-03): a quote request for extra headcount counts as add_staff; transfers to Cloudstaff and a new prospect's first role do not. In BRIEF_V2.
   - `prep` now writes `index.parquet` (th, msg_no, mkey, xlsx row, sent): the local link from each scrubbed digest message back to the original email, which survives a new export via mkey. With `people.parquet` (placeholder -> address) the user can view scrubbed and real text side by side. Both stay local.
   - Staff-raised complaints (user decision 2026-12-03: capture them, kept apart from client complaints): the complaint net includes `cs_staff` messages again; `complaints.py` adds `raised_by` (client / staff) and a `writer` field for the model; the old `complaints.parquet` was tagged in place (1,916 client, 153 staff). Thread brief v2 has a `staff_concern` signal, but staff-heavy threads are mostly outside "worthwhile", so the complaint net is where staff concerns are really caught.
   - **Full run set up** in `work/full_run/`: `prep --all --batch-size 45` → 394 batches (`batches/b000`…`b393`), shuffled so any first N are a random sample; `sample.parquet`, `index.parquet`. Scrub each wave into `scrubbed/` (scrub a folder holding just that wave's batches, as with `pilot_in/`); agents write `out/bNNN.jsonl`; `thread_sample.py merge --out work/full_run`.
   - **Pilot (2026-12-03): b000–b019 done, 900 threads, Sonnet, scrubbed.** 900/900 valid, 529/529 evidence quotes verbatim, confidence median 0.8 (3.9% below 0.6). "other" topic 2.7% (subject rules: 30%). Signals: complaint 13.1%, payment problem 6.1%, add staff 5.6%, replacement 4.8%, reduce 4.6%. Derived churn risk: high 5.3%, medium 13.1%, low 8.3%. Main caveats the agents raised: truncated long threads (outcome guessed) and date-only 00:00 timestamps scrambling message order.
   - **Cost / limit:** about 120–160k tokens per batch (~140k average), so ~55M for the full run. The pilot hit the user's 5-hour individual spend limit after ~24 Sonnet agents this session (b013/b018/b019 had finished writing; verified). At that rate the remaining 374 batches need roughly 15+ limit windows unless the limit is raised or the API is used.
   - The full run uses scrubbed text (user decision).
   - **Brief v2.1 and run rebuilt (2026-12-03):** see `FULL_RUN.md`, which is now the runbook for the full run. Summary:
     - The user approved the digest fixes and added `staff_involved` (resolved to emails / CSID locally), `reduce_reason` and `competitor_or_insourcing`. Headcount numbers were not added.
     - 2,197 unanswered client threads were added, with follow-up notes. 89% had some follow-up within 7 days: same contact by email 39%, call/meeting/task 22%, someone else at the client 28%.
     - 443 batches in total. The v2.0 pilot moved to `work/full_run_pilot_v20/`.
     - New scripts: `full_run.py` (wave runner), `followup.py`, `gaps.py`, `validate.py`.
     - `clients.py` reads confirmed domains from the gaps readout (`unmatched_domains` sheet, `confirm_shortcode`).
     - Gaps readout: OneDrive `Hubspot email analysis/Hubspot gaps readout.xlsx`. Model not finally chosen; recommendation is Sonnet via in-session agents (about 175–200k tokens per 45-thread batch, so roughly 430 batches for 17.7k worthwhile threads).
3. **Which model for the full run:** settled in practice: Sonnet via in-session agents, waves of 10 (see `FULL_RUN.md`).
   - For production, via the API, Haiku 5.5 is about 20× cheaper per token, and the Batch API halves either. Still open; see decision 1 in `ML_TRANSITION_PLAN.md`.
4. **Production design** (planned 2026-12-07 in `ML_TRANSITION_PLAN.md`, not started; the outline below is the original proposal):
   - deterministic layer
   - local text classifier on LLM labels, routing low-confidence and high-stakes cases to Claude via the Batch API with structured outputs
   - monthly retraining and an audit sample
   - **Blocked on:** whether there is an API key, and whether policy allows sending client emails to the API.
   - A free first step: prototype the topic classifier on the existing labels. **Done as a quick baseline on 2026-12-07** (TF-IDF + logistic regression, 10,305 threads, held-out clients): numbers in `ML_TRANSITION_PLAN.md`, "Early baseline".
5. **Waiting on the user**:
   - hand labels in `Client complaints - validation sample.xlsx` (then run `complaints.py score --human`)
   - shortcodes for unmatched domains
   - the competitor flags logged as "worth a look" in `FULL_RUN.md` (b209 th 22129, b211 th 133535, b226 th 128462, b235 th 155223, b242 th 27959 and 2228, b240 th 68893, b245 th 154707 and 29459)
   - the decisions listed in `ML_TRANSITION_PLAN.md`

## Gotchas

- Windows plus Git Bash: patching Python through heredocs turned `\b` into a backspace (`\x08`) twice. Use the Edit tool for regexes, and check with `grep -c $'\x08'`.
- `PYTHONIOENCODING=utf-8` is needed when printing email text.
- Agents sometimes write part files and `cat` them together; check the output folder for leftover `*_part*.jsonl`.
- The pipeline code is committed on branch `ub-reason-llm-spotchecks` (latest `393cfe2`, ML transition plan). Commit only when the user asks, and never commit outputs (they contain client data).
- StaffCentral's `Customer Issued Email` sometimes holds a client contact's or a shared mailbox's address (e.g. a staffer listed with the client manager's address). `scrub.py` keeps an address only when it is unique and its local part carries the staffer's own name or username (3,301 kept, 247 dropped).
- `full_run.py repair` doesn't add missing keys. When `status` says a batch is invalid because one thread lacks a key (b216 lacked `suggested_topic`), add it as null by hand and log the fix in `repairs.log`, or relabel the batch.
- `labels.parquet` only updates when `merge` runs. The explorer and the baseline script read `out/` directly, so they can be newer than it.
