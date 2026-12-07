# Full thread-labelling run: runbook and status

This is for whoever continues the full run, whether a new Claude session or the user. Read `HANDOFF.md` first for the background.

## What the run is

- **Threads:** 19,907 in total.
  - 17,710 worthwhile threads from `catalog.py`
  - 2,197 client threads with no Cloudstaff reply in the thread, from `followup.py`. These carry a `note` saying what happened outside the thread: an email to the same contact, a call or meeting, or nothing within 7 days.
- **Labeller:** in-session Sonnet agents.
- **Brief:** v2.1 (`thread_sample.py` `BRIEF_V2`).
- **Text:** waves 1–12 (b000–b119) were scrubbed by `scrub.py`. **From wave 13 (b120) on, agents read the original text** (user decision 2026-12-04), staged in `original/` with each sender's email added to `from`. `staff_involved` then holds emails or full names, which `merge` matches to StaffCentral CSIDs. `wave --scrub` goes back to scrubbing.
- **Batches:** 443 batches of 45 threads, shuffled, so any first N batches are a random sample.

**Brief v2.1** (decided 2026-12-03) adds the following to v2:
- **Digest changes:**
  - Long threads show the first 2 messages and the last ones, so the outcome is visible.
  - Date-only times show as "(time unknown)".
  - A client-address sender with a Cloudstaff-style display name but no roster match shows as "Cloudstaff staff?".
  - An exact repeat of a message (same sender, same words) is shown once.
- **New fields:**
  - `staff_involved`: placeholders the model returns (waves 1–12), or emails / full names (from wave 13). `merge` turns them into real email addresses and StaffCentral CSIDs, locally. A name gets a CSID only when it matches exactly one person in StaffCentral.
  - `reduce_reason`
  - a `competitor_or_insourcing` signal
- **Not added:** no headcount numbers. Add and reduce staff stay yes/no indicators.

The v2.0 pilot (900 threads) is kept in `work/full_run_pilot_v20/` for comparison. It is not part of this run.

Folder: OneDrive `Data Engineering/Hubspot email analysis/work/full_run/`

| Path | What |
|---|---|
| `batches/bNNN.jsonl` | unscrubbed digests. Local only, never given to an agent |
| `scrubbed/bNNN.jsonl` | what agents read in waves 1–12 |
| `original/bNNN.jsonl` | what agents read from wave 13: original text plus sender emails |
| `brief_original.md` | the brief for original-text batches (no placeholder wording) |
| `out/bNNN.jsonl` | agent labels |
| `brief.md` | the brief agents read |
| `sample.parquet` | thread list, with `run_group` = worthwhile / unanswered |
| `index.parquet` | each digest message → `mkey` + xlsx row, so you can go back to the original email |
| `scrubbed/people.parquet` | placeholder → real address / CSID. Local only |

Inputs come from `work/pipeline/` (steps 1–6 rebuilt 2026-12-03), plus `catalog/unanswered.parquet` from `followup.py`.

**User decision (2026-12-03, scrubbed waves only):** leftover first names in the scrubbed text are acceptable. Don't tighten the scrubber for them. Emails, links and phone numbers must still be 0 in every wave's leak check.

## Running a wave (10 batches)

Run from the repo root with `.venv/Scripts/python.exe`. Set `PYTHONIOENCODING=utf-8`.

1. `python data_engineering/hubspot/full_run.py status` shows done / invalid / staged / waiting.
2. `python data_engineering/hubspot/full_run.py wave --n 10` does three things:
   - stages the next 10 unlabelled batches in `original/` (or scrubs them, with the leak check, if given `--scrub`)
   - deletes invalid outputs so those batches get relabelled
   - prints the batch ids

   With `--scrub`, check the leak line: emails, urls and phones must all be 0.
3. Launch one agent per batch, all in one message so they run in parallel:
   - `model: sonnet`, `subagent_type: general-purpose`
   - prompt from `python data_engineering/hubspot/full_run.py prompt --batch bNNN`
4. When they finish, run `full_run.py repair` and then `full_run.py status`. `repair` logs each change to `repairs.log`. It fixes two things:
   - near-miss subtopics, snapped to the valid list
   - `staff_involved` tags: a truncated tag is closed only if that tag occurs in the thread, and generic `<CS_PERSON>` tags are dropped
   - An agent stopped by the spend limit often still wrote a complete file. `status` checks thread count, order and schema, so trust it.
   - Anything `invalid` or still `staged` goes into the next wave.
5. After each few waves, run `python data_engineering/hubspot/thread_sample.py merge --out <full_run>`. It writes `labels.parquet`, with churn risk and the staff emails / CSIDs worked out.
6. `status` does not check that evidence quotes are verbatim. Every few waves, run `python data_engineering/hubspot/evidence_check.py <full_run> --from <first> --to <last>`. It looks for each quote in its thread's digest, ignoring case and whitespace, and lists any it can't find.
7. To show the new labels in the Client Thread Explorer, rebuild it with `prep_explorer.py --labels <full_run>` (see `explorer/README.md`). It reads `out/` directly, so it doesn't need `merge`.

## Limits and cost

- About 140k tokens per batch, so ~60M for 443 batches.
- The user's 5-hour individual spend limit was reached after about 24 Sonnet agents in the first window. In the second window it was reached after about 41 agents, partway through wave 4. Plan about 3 waves per limit window.
- When an agent fails with "spend limit", stop and wait for the reset. Don't launch new ones until then.
- On 2026-12-07, 3 waves (30 agents, ~114–144k tokens each) ran in one window without reaching the limit.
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
| 2026-12-03 21:10 | wave 8: b070–b079 | 450/450 valid, no repairs | 122–150k tokens per batch. Totals: 80/443, 3,600 threads |
| 2026-12-04 08:30 | wave 11: b100–b109 | 450/450 valid after `repair` (4 generic `<CS_PERSON>` tags dropped from staff_involved) | Totals: 110/443, 4,950 threads |
| 2026-12-04 | wave 12: b110–b119 | 450/450 valid, no repairs | Stopped here as asked. Totals: 120/443 batches, 5,400 threads; evidence 3,119/3,119 verbatim (including b113, which checked its quotes by eye only) |
| 2026-12-04 | **switch to original text (user decision)** | From b120, agents read `original/` with `brief_original.md`; staff_involved = emails / names. `merge` resolves names to CSIDs by full name, or by a name unique among the thread client's StaffCentral staff | Waves 1–12 stay on scrubbed text |
| 2026-12-04 | wave 13: b120–b129 (first original-text wave) | 450/450 valid, no repairs; evidence 270/270 verbatim | 423 staff_involved entries (55 emails), 234 resolve to a CSID. Totals: 130/443, 5,850 threads |
| 2026-12-04 | wave 14: b130–b139 | 450/450 valid, no repairs; evidence 251/251 verbatim | Totals: 140/443, 6,300 threads |
| 2026-12-04 | wave 15: b140–b149 | 450/450 valid, no repairs; evidence 268/268 verbatim | Totals: 150/443, 6,750 threads |
| 2026-12-04 | wave 16: b150–b159 | 450/450 valid, no repairs; evidence 242/242 verbatim | Totals: 160/443, 7,200 threads |
| 2026-12-04 ~17:00 | wave 17 first launch | All 10 agents hit the spend limit (after ~40 agents in the window: waves 13–16); none wrote output | Relaunched 20:11 after the 19:10 reset |
| 2026-12-04 20:30 | wave 17: b160–b169 | 450/450 valid, no repairs; evidence 246/246 verbatim | Totals: 170/443, 7,650 threads |
| 2026-12-04 | wave 18: b170–b179 | 450/450 valid, no repairs; evidence 245/245 verbatim (1 differs only in whitespace) | Totals: 180/443, 8,100 threads |
| 2026-12-04 | wave 19: b180–b189 | 450/450 valid, no repairs; evidence 264/264 verbatim | Totals: 190/443, 8,550 threads |
| 2026-12-04 | wave 20: b190–b199 | 9 of 10 valid; b197 invalid (relabelled in wave 21). Evidence 265/266 verbatim: b192 th 23775 `escalation_to_management` quote not found in the thread | Not logged at the time; row added 2026-12-07 from file dates and `status` |
| 2026-12-07 | wave 21: b197 (relabel, was invalid) + b200–b208 | 450/450 valid, no repairs | 114–134k tokens per batch, no spend limit hit. Agents mostly unsure about outcome when same-day message order is unknown, and add_staff when the role isn't stated as new. Totals: 209/443, 9,405 threads |
| 2026-12-07 | wave 22: b209–b218 | 450/450 valid after a manual fix: b216 th 13856 was missing the `suggested_topic` key (added as null, topic not `other`; logged in `repairs.log`) | 118–144k tokens per batch, no spend limit hit (20 agents this window). b212/b216/b218 each edited one quote after their own check. Competitor flags worth a look: b209 th 22129 (client direct-hired 8 staff), b211 th 133535 (contractor taken in-house). Totals: 219/443, 9,855 threads |
| 2026-12-07 | wave 23: b219–b228 | 450/450 valid, no repairs | 118–138k tokens per batch; no spend limit hit after 30 agents this window. b226 th 128462 (client buying out staff to hire directly) worth a competitor-flag check. Totals: 229/443, 10,305 threads |
| 2026-12-07 | **checkpoint after wave 23** | `status`: 229 done, 0 invalid, 214 waiting. Evidence check over b190–b228: 1,079/1,080 verbatim (the b192 miss above) | Next batch is b229. `labels.parquet` is stale (5,850 rows, from wave 13); re-run `merge` before using it. The explorer was rebuilt with these labels (see below) |
| 2026-12-03 21:25 | wave 10: b090–b099 | 450/450 valid, no repairs | 30 agents in the 21:10 window, no limit hit. Totals: 100/443 batches, 4,500 threads; evidence 2,570/2,570 verbatim |
| 2026-12-03 | wave 9: b080–b089 | 450/450 valid, no repairs | Stopped here as asked. Totals: 90/443 batches, 4,050 threads, 751 clients; evidence 2,284/2,284 verbatim. Agents' reports still show a few real first names left by the scrubber (known residual) |
| 2026-12-03 14:57 | wave 7: b060–b069 | 450/450 valid, no repairs | b066 said it used a "labelling script"; spot-check shows normal, thread-specific summaries and label spread, so kept. b063 marked about half as many signals per thread as the other batches (0.24 vs ~0.5): a candidate for the human validation sample. Totals: 70/443, 3,150 threads |
| 2026-12-03 14:50 | wave 6: b050–b059 | 450/450 valid, no repairs | First wave on the tightened competitor definition: 5 flags (1.1%), all genuine (other providers, buy-out, onshoring, in-person hire). 128–141k tokens per batch. Totals: 60/443 batches, 2,700 threads |
| 2026-12-03 | **brief change after b049 (user approved)** | `competitor_or_insourcing` tightened: an existing client's work leaving or at risk; not prospects comparing vendors, not partners, not teams moving TO Cloudstaff. `churn_risk()` now ignores the signal on sales-stage / new-prospect threads (fixes 5 of the 7 false flags in b000–b049; 2 remain: a partner org and a move-in). Old brief kept as `brief_v2.1_until_b049.md` | Batches from b050 use the new wording |
| 2026-12-03 14:45 | **stopped after wave 4 (user's instruction)**; then wave 5 started on request | 40/443 batches, 1,800 threads | Next: `full_run.py status` → `wave --n 10` → launch → `repair` → `status`. Roughly 3 waves fit in a 5-hour limit window |

## After the run

The plan for moving to ML classifiers plus an LLM for the hard labels is in `ML_TRANSITION_PLAN.md`. Its Phase 0 covers the steps below.

- `merge` → `labels.parquet`.
- Roll up to client × month: signals, sentiment, add/reduce indicators, reduce reasons, competitor mentions, complaints (`raised_by` client vs staff), reply times, follow-up on unanswered threads. Join on `thread_id` → catalog (client, first/last date).
- Join `staff_involved_csid` to StaffCentral / PB4108 / staff NPS.
- Compare `reduce_reason` with the reasons recorded in the disengagement tickets (PB4108), which is the system of record.
- Human validation:
  - `python data_engineering/hubspot/validate.py sample --run work/full_run` writes `Thread labels - validation sample.xlsx` (blind, 120 threads).
  - The user fills it.
  - `validate.py score` gives the accuracy figures.
- Add the outputs to `export.py`. The explorer already shows them (`--labels`, since 2026-12-07).
