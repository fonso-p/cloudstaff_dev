# Handoff: HubSpot email analysis (as of 2026-12-07)

This file is for a new Claude session continuing this work. Read it first, then `data_engineering/CATALOG.md` (the Hubspot section). The memory note `hubspot-email-tab` covers the same ground in short form.

## Where things stand (2026-12-07)

- **Full LLM labelling run:** All 443 batches done (19,907 threads), 0 invalid: main run complete 2026-12-14 (wave 45, b434–b442). From b369 `wave` orders messages by reply links (who quoted whom) before UTC times (`msg_order.py`; FULL_RUN.md 2026-12-11). From b369 the brief (v2.3) also asks `signal_emails` (for every signal, every message that shows it). Full-text backfills: cp (c01–c50, complaint/praise and their emails for 1,598 threads) is done (2026-12-15); group1 (`fulltext.py` g001–g211, full relabel of 1,548 threads with hidden messages) is running: g001–g035 done 2026-12-15, `merge` overlays passing group1 batches onto labels.parquet (`label_source`); `fulltext.py table` builds `signal_messages.parquet`. See FULL_RUN.md 2026-12-11. From b339 the brief (v2.2) has two more reduce_reason values (resigned_not_replaced, service_or_billing_dissatisfaction), a bare "business reasons" counts as not_stated, a new `notice_period_dispute` signal (not backfilled) and a `praise_target` key (staff / cloudstaff / both). The 676 reduce_staff reasons and the 491 praise targets in b000–b338 were re-checked on original text and applied (2026-12-10); see "Re-checking reduce_reason" in FULL_RUN.md. `labels.parquet` is current (all 19,907 threads, merged 2026-12-15, with `client_status` from MyStaff dates; LABEL_CATALOG.md describes every field). Carry on with `FULL_RUN.md` (runbook and status log). Run more waves only when the user asks.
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
