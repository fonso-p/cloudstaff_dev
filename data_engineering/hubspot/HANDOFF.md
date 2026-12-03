# Handoff: HubSpot email analysis (as of 2026-12-03)

This file is for a new Claude session continuing this work. Read it first, then `data_engineering/CATALOG.md` (the Hubspot section). The memory note `hubspot-email-tab` covers the same ground in short form.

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

- `2026-12-02_Client_Thread_Explorer.html`: offline HTML page (17 MB, contains client emails, confidential).
- `Hubspot email analysis.xlsx`: complaints, client summary, useful threads, topics, unmatched domains, timeline sample.
- `Client complaints - validation sample.xlsx`: 217 rows for the user to hand-label (**not done yet**).
- `Thread sample - LLM labels.xlsx`: the 434-thread sample with Sonnet labels and summaries.
- `work/complaints_llm/`: complaint candidates and LLM outputs (`out/`), the blind judge (`judge/`), merged `complaints.parquet`.
- `work/thread_sample/`: thread sample with Sonnet labels (`out/`), Haiku labels (`out_haiku/`) and Haiku-on-scrubbed labels (`out_haiku_scrubbed/`, batches b00–b01 only).

Everything else (the pipeline parquet files) was in an old session scratchpad and has to be rebuilt with steps 1–6.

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

1. **Scrubber refinements** discussed but not yet built:
   - When two thread participants share a first name, use a generic `<PERSON>` rather than one person's token (today the first match wins, which can attach a name to the wrong person).
   - Detect Cloudstaff staff who send from a client domain (they are labelled `CLIENT_PERSON` today).
   - Re-check the outcome field, which dipped 73% → 69% on scrubbed text. This may be noise.
2. **Brief for the full thread run**:
   - Add the sub-categories (draft in the conversation: e.g. Billing → invoice query / disputed charge / late payment / credit note / suspension / invoice contacts).
   - Define "add staff" precisely, and compute churn risk from labels rather than asking for it.
   - Then re-test Haiku on the ~60 threads where the two models disagreed.
3. **Which model for the full run** (19.3k useful threads):
   - With in-session agents, Haiku costs about the same tokens as Sonnet, and Sonnet is better on add-staff.
   - Via the API, Haiku 5.5 is about 20× cheaper per token, and the Batch API halves either.
   - The user has not decided.
4. **Production design** (proposed, not started):
   - deterministic layer
   - local text classifier on LLM labels, routing low-confidence and high-stakes cases to Claude via the Batch API with structured outputs
   - monthly retraining and an audit sample
   - **Blocked on:** whether there is an API key, and whether policy allows sending client emails to the API.
   - A free first step: prototype the topic classifier on the existing labels.
5. **Waiting on the user**:
   - hand labels in `Client complaints - validation sample.xlsx` (then run `complaints.py score --human`)
   - shortcodes for unmatched domains

## Gotchas

- Windows plus Git Bash: patching Python through heredocs turned `\b` into a backspace (`\x08`) twice. Use the Edit tool for regexes, and check with `grep -c $'\x08'`.
- `PYTHONIOENCODING=utf-8` is needed when printing email text.
- Agents sometimes write part files and `cat` them together; check the output folder for leftover `*_part*.jsonl`.
- Nothing in `data_engineering/hubspot/` is committed yet (branch `ub-reason-llm-spotchecks`). Commit only when the user asks, and never commit outputs (they contain client data).
