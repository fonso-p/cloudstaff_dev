# Full thread-labelling run: runbook and status

This is for whoever continues the full run, whether a new Claude session or the user. Read `HANDOFF.md` first for the background.

## What the run is

- **Threads:** 19,907 in total.
  - 17,710 worthwhile threads from `catalog.py`
  - 2,197 client threads with no Cloudstaff reply in the thread, from `followup.py`. These carry a `note` saying what happened outside the thread: an email to the same contact, a call or meeting, or nothing within 7 days.
- **Labeller:** in-session Sonnet agents.
- **Brief:** v2.1 (`thread_sample.py` `BRIEF_V2`).
- **Text:** scrubbed by `scrub.py` before any agent reads it.
- **Batches:** 443 batches of 45 threads, shuffled, so any first N batches are a random sample.

**Brief v2.1** (decided 2026-12-03) adds the following to v2:
- **Digest changes:**
  - Long threads show the first 2 messages and the last ones, so the outcome is visible.
  - Date-only times show as "(time unknown)".
  - A client-address sender with a Cloudstaff-style display name but no roster match shows as "Cloudstaff staff?".
  - An exact repeat of a message (same sender, same words) is shown once.
- **New fields:**
  - `staff_involved`: placeholders the model returns. `merge` turns them back into real email addresses and StaffCentral CSIDs, locally.
  - `reduce_reason`
  - a `competitor_or_insourcing` signal
- **Not added:** no headcount numbers. Add and reduce staff stay yes/no indicators.

The v2.0 pilot (900 threads) is kept in `work/full_run_pilot_v20/` for comparison. It is not part of this run.

Folder: OneDrive `Data Engineering/Hubspot email analysis/work/full_run/`

| Path | What |
|---|---|
| `batches/bNNN.jsonl` | unscrubbed digests. Local only, never given to an agent |
| `scrubbed/bNNN.jsonl` | what agents read |
| `out/bNNN.jsonl` | agent labels |
| `brief.md` | the brief agents read |
| `sample.parquet` | thread list, with `run_group` = worthwhile / unanswered |
| `index.parquet` | each digest message → `mkey` + xlsx row, so you can go back to the original email |
| `scrubbed/people.parquet` | placeholder → real address / CSID. Local only |

Inputs come from `work/pipeline/` (steps 1–6 rebuilt 2026-12-03), plus `catalog/unanswered.parquet` from `followup.py`.

## Running a wave (10 batches)

Run from the repo root with `.venv/Scripts/python.exe`. Set `PYTHONIOENCODING=utf-8`.

1. `python data_engineering/hubspot/full_run.py status` shows done / invalid / scrubbed / waiting.
2. `python data_engineering/hubspot/full_run.py wave --n 10` does three things:
   - scrubs the next 10 unlabelled batches, with the leak check
   - deletes invalid outputs so those batches get relabelled
   - prints the batch ids

   Check the leak line: emails, urls and phones must all be 0.
3. Launch one agent per batch, all in one message so they run in parallel:
   - `model: sonnet`, `subagent_type: general-purpose`
   - prompt from `python data_engineering/hubspot/full_run.py prompt --batch bNNN`
4. When they finish, run `full_run.py repair` and then `full_run.py status`. `repair` logs each change to `repairs.log`. It fixes two things:
   - near-miss subtopics, snapped to the valid list
   - `staff_involved` tags: a truncated tag is closed only if that tag occurs in the thread, and generic `<CS_PERSON>` tags are dropped
   - An agent stopped by the spend limit often still wrote a complete file. `status` checks thread count, order and schema, so trust it.
   - Anything `invalid` or still `scrubbed` goes into the next wave.
5. After each few waves, run `python data_engineering/hubspot/thread_sample.py merge --out <full_run>`. It writes `labels.parquet`, with churn risk and the staff emails / CSIDs worked out.

## Limits and cost

- About 140k tokens per batch, so ~60M for 443 batches.
- The user's 5-hour individual spend limit was reached after about 24 Sonnet agents in the first window. In the second window it was reached after about 41 agents, partway through wave 4. Plan about 3 waves per limit window.
- When an agent fails with "spend limit", stop and wait for the reset. Don't launch new ones until then.
- The user chose waves of 10 (2026-12-03).

## When the user confirms unmatched domains

1. The user fills `confirm_shortcode` (a shortcode, or NOT_CLIENT) in the `unmatched_domains` sheet of `Hubspot email analysis/Hubspot gaps readout.xlsx`. `clients.py` reads it automatically.
2. Re-run `signals.py`, then `timeline.py build`, then `catalog.py`, then `followup.py`, all into `work/pipeline`.
3. Run `thread_sample.py prep --work work/pipeline --out work/full_run --all --append`. This adds only the new threads, as new batches after the last one. Then carry on with waves.
4. Run `gaps.py --work work/pipeline --run work/full_run` to refresh the readout. The shortcodes the user typed are kept.

## Status log

Add one line per wave.

| Date | Batches | Result | Notes |
|---|---|---|---|
| 2026-12-03 | wave 1: b000–b009 | 450/450 valid after `repair` (1 near-miss subtopic); evidence 100% verbatim | ~128–155k tokens per batch. staff_involved on 22% of threads, nearly all resolve to an email |
| 2026-12-03 | wave 2: b010–b019 | 450/450 valid, no repairs; evidence 100% verbatim | 128–151k tokens per batch. Agents keep flagging staff written as "client" (roster misses) |
| 2026-12-03 | wave 3: b020–b029 | 450/450 valid, no repairs | no spend limit hit after ~31 agents this window |
| 2026-12-03 | wave 4: b030–b039 | 450/450 valid | Spend limit hit mid-wave after ~41 agents in the window (reset 14:30). 7 agents had written complete files; b031/b038 fixed by `repair` (staff_involved: a truncated tag and generic `<CS_PERSON>`); b033 relabelled after the reset |
| 2026-12-03 14:35 | wave 5: b040–b049 | 450/450 valid, no repairs | 121–160k tokens per batch. Review of all 24 competitor_or_insourcing flags so far: ~17 are real churn signals; ~5 are prospects comparing vendors, 1 a partner org, 1 a team moving TO Cloudstaff. Open question to the user |
| 2026-12-03 14:57 | wave 7: b060–b069 | 450/450 valid, no repairs | b066 said it used a "labelling script"; spot-check shows normal, thread-specific summaries and label spread, so kept. b063 marked about half as many signals per thread as the other batches (0.24 vs ~0.5): a candidate for the human validation sample. Totals: 70/443, 3,150 threads |
| 2026-12-03 14:50 | wave 6: b050–b059 | 450/450 valid, no repairs | First wave on the tightened competitor definition: 5 flags (1.1%), all genuine (other providers, buy-out, onshoring, in-person hire). 128–141k tokens per batch. Totals: 60/443 batches, 2,700 threads |
| 2026-12-03 | **brief change after b049 (user approved)** | `competitor_or_insourcing` tightened: an existing client's work leaving or at risk; not prospects comparing vendors, not partners, not teams moving TO Cloudstaff. `churn_risk()` now ignores the signal on sales-stage / new-prospect threads (fixes 5 of the 7 false flags in b000–b049; 2 remain: a partner org and a move-in). Old brief kept as `brief_v2.1_until_b049.md` | Batches from b050 use the new wording |
| 2026-12-03 14:45 | **stopped after wave 4 (user's instruction)**; then wave 5 started on request | 40/443 batches, 1,800 threads | Next: `full_run.py status` → `wave --n 10` → launch → `repair` → `status`. Roughly 3 waves fit in a 5-hour limit window |

## After the run

- `merge` → `labels.parquet`.
- Roll up to client × month: signals, sentiment, add/reduce indicators, reduce reasons, competitor mentions, complaints (`raised_by` client vs staff), reply times, follow-up on unanswered threads. Join on `thread_id` → catalog (client, first/last date).
- Join `staff_involved_csid` to StaffCentral / PB4108 / staff NPS.
- Compare `reduce_reason` with the reasons recorded in the disengagement tickets (PB4108), which is the system of record.
- Human validation:
  - `python data_engineering/hubspot/validate.py sample --run work/full_run` writes `Thread labels - validation sample.xlsx` (blind, 120 threads).
  - The user fills it.
  - `validate.py score` gives the accuracy figures.
- Add the outputs to `export.py` and the explorer.
