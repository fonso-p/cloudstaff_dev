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

## Re-checking reduce_reason (2026-12-10)

**Brief changes from b339 on (user decisions 2026-12-10):**
- `reduce_reason` gains `resigned_not_replaced` and `service_or_billing_dissatisfaction`, and every reason gets a one-line definition (`thread_sample.py` `REDUCE_REASON_HELP`). A bare "business reasons" / "business decision" (or that tick-box on a disengagement form) is `not_stated`.
- New signal `notice_period_dispute`: the client disputes or pushes back on the notice period or its charges. Not backfilled for b000–b338 (b339 on only). `churn_risk()` does not use it yet.

The 676 reduce_staff threads in b000–b338 get their reason relabelled, blind to the old one, all on **original text** (user decision): b000–b119, first labelled on scrubbed text, are staged as original text into `reasons/src/` (the main run's `scrubbed/` and `out/` are untouched). Nothing else about these threads changes.

1. `full_run.py reasons stage --upto b338` (done) writes `reasons/in/r00`–`r15`, `reasons/brief_reasons.md` and `reasons/manifest.json` (th → source batch). Re-staging with `--force` moves the output of any batch whose input changed to `reasons/out_scrubbed/` (r00–r05 were first labelled on scrubbed text; kept for comparison).
2. The 10 bare "business reasons" threads labelled before the rule existed were set to `not_stated` by hand (logged as `# rule fix` in `reasons.log`).
3. Launch one Sonnet agent per batch with the prompt from `full_run.py reasons prompt --batch rNN`.
4. `full_run.py reasons status` checks keys, values, order, and that each `reason_quote` is in its thread.
5. `full_run.py reasons apply` writes the new reasons into `out/bNNN.jsonl`, logging every old → new change to `reasons/reasons.log` (so they can be put back). Then re-run `merge`.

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
| 2026-12-07 | wave 24: b229–b238 | 450/450 valid, no repairs; evidence 237/237 verbatim | 113–137k tokens per batch, no spend limit hit. Competitor flag worth a look: b235 th 155223 (roles "absorbed internally"). Totals: 239/443, 10,755 threads |
| 2026-12-07 | wave 25: b239–b248 | 450/450 valid, no repairs; evidence 251/252, and the one miss is a false alarm: b248 th 4045's quote spans a literal `\n` (backslash-n) in the source text, which `evidence_check.py` doesn't treat as whitespace | 103–139k tokens per batch; no spend limit hit after 20 agents this window. Competitor flags worth a look: b242 th 27959 ("alternative internal arrangement"), b242 th 2228 (staff buy-out), b240 th 68893, b245 th 154707 (non-solicit fee query) and th 29459 ("hire from a different channel"), the last two marked uncertain by the agent. Totals: 249/443, 11,205 threads |
| 2026-12-07 | wave 26: b249–b258 | 450/450 valid, no repairs; evidence 252/252 verbatim (including b257 th 124188, whose quote the agent shortened after its own check) | 112–143k tokens per batch; no spend limit hit after 30 agents this window. No new competitor flags. Totals: 259/443 (58.5%), 11,655 threads |
| 2026-12-08 | wave 27: b259–b268 | 450/450 valid, no repairs; evidence 236/237, and the one miss is a false alarm: b265 th 3868's quote is verbatim in the thread (checked by hand, cause not traced) | 123–143k tokens per batch, no spend limit hit (first wave this window). No stray files left by agents. Competitor flags worth a look: b260 th 21571 ("explore other service providers"), b263 th 7035 (client hiring a local Controller). Not flagged, correctly: b268 th 113085 (a team moving TO Cloudstaff from optiBPO). Totals: 269/443 (60.7%), 12,105 threads |
| 2026-12-08 | wave 28: b269–b278 | 450/450 valid, no repairs; evidence 248/248 verbatim | 108–137k tokens per batch; no spend limit hit after 20 agents this window. **`evidence_check.py` fixed:** it searched only JSON-encoded text, where a line break is a literal `\n`, so quotes spanning a line break were reported missing. It now also searches the plain text. Re-run b120–b278: 4,150/4,150 verbatim, so the earlier misses (b192, b248, b265) were all the checker. Competitor flags worth a look: b274 th 73556 (estimating moving in-house to Sydney), b274 th 63429 (staff buy-out), b271 th 8417 (10 open roles "not recruit within Cloudstaff"; the source email is cut off mid-word), b278 th 105071 ("different direction with sourcing", marked uncertain by the agent). Not flagged, correctly: b273 th 82679 (team moving from GoTeam to Cloudstaff). Totals: 279/443 (63%), 12,555 threads |
| 2026-12-08 | **pasted Cloudstaff emails marked from b279 (user approved)** | New `pasted.py`. A client sometimes pastes a Cloudstaff email into their own message without a reply header (e.g. th 143489, a client pasting a BDM's reply). It also catches Cloudstaff replies quoted under foreign-language headers that threads.py doesn't split, and invoices or billing notices forwarded through a client mailbox. `wave` now wraps these blocks in "[Pasted Cloudstaff email …]" markers (or "[This text carries a Cloudstaff signature …]" when the whole message is Cloudstaff-signed), and `brief_original.md` says never to take that text as the sender's words. `signals.py` (on its next rebuild) and `staff_mentions.py` drop it from the sender's own words. Corpus: 156 non-Cloudstaff messages flagged (54 mid-message, 102 whole-message); 11 complaint keyword hits among them | Already labelled (b000–b278): only 7 threads contain such a block, and 1 evidence quote comes from inside one: b147 th 2213 `urgent_request` ("Can you please request they action on their end ASAP?"). Left as is. Batches b000–b278 are not re-staged |
| 2026-12-08 | **UTC times and time order from b279 (user approved)** | Header times are in the quoter's local zone with no offset written, so digests mixed time zones and showed replies before the email they answer. New `signals.message_utc()`: one UTC time per message, using each quoter's offset learned from the data. Messages quoted both by a client contact (zone from MyStaff) and by the quoter give local minus UTC; 3283 quoters have an offset. Example: a US-based BDM comes out on US Eastern, not Manila. A Cloudstaff quoter with no address uses the HubSpot logger's address (the newest sender in 97% of cases). Others fall back to the old rule and are shown "(approx.)", about 37% of timed messages. `wave` now shows "YYYY-MM-DD HH:MM UTC", sorts messages by it (before and after the "[… not shown]" marker separately; date-only messages at the start of their day), and gives each message `n` = its position for index.parquet. `complaint_emails.py` uses `n`, and the brief explains UTC/"(approx.)" and to ignore `n` | Checked on th 143489: now in true order, and the two copies of the same email now agree (22:05 UTC, were 10:05 and 22:05). Not changed: batches b000–b278, and the reply-time numbers in `signals.py` (still the old Manila rule; could use the learned offsets at the next rebuild) |
| 2026-12-08 | wave 29: b279–b288 (first wave with UTC times and pasted-email marking) | 450/450 valid, no repairs; evidence 242/242 verbatim | 110–138k tokens per batch, no spend limit hit (30 agents this window). Staging: 240 of 450 threads re-ordered by UTC; 0 pasted Cloudstaff blocks in this wave. Agents still mark outcome unsure when same-day order is unreliable. b279 th 11765 still reads out of order (the client's request comes after the replies to it). The raw header times are already in that order, so the UTC sort didn't cause it, but the quoter offsets there are worth a check. Competitor flags worth a look: b280 th 89745 (staff moving to work directly with REMMAP), b284 th 146268 (CEO "may want to pull the project from Cloudstaff"), b287 th 8045 (two positions sourced in office), b287 th 2751 (IT subscription moved to PBT; likely not churn). Not flagged, borderline: b287 th 6000 ("progress with onshore candidate"). Not flagged, correctly: b285 th 31677 (the "India resources" are another client's Cloudstaff staff; the client wants a replacement within Cloudstaff). That thread is logged under Kelle's Transport but its people are from SOAR / Insur-Fi, and its two "(approx.)" times put a reply before the introduction it answers. Totals: 289/443 (65%), 13,005 threads |
| 2026-12-09 | wave 30: b289–b298 | 450/450 valid, no repairs; evidence 250/250 verbatim | 118–148k tokens per batch, no spend limit hit (first wave this window). Staging: 255 of 450 threads re-ordered by UTC; 0 pasted Cloudstaff blocks. No stray files left (b298 listed `out\` in its own check but changed nothing). Agents again mostly unsure about add_staff when the role isn't stated as new, and about outcome when same-day order is unclear. Competitor flags (4): b289 th 17963 (four staff moved in-house, 90 days' notice), b289 th 75436 (admin role brought in-house), b293 th 106701 (client wants to hire a resigning staff member directly), b298 th 4307 (trialling another VA firm's candidate, Cloudstaff on hold). Worth a look: b293 th 103459 ("Formal Notice of Dissatisfaction" in the subject only, so no complaint signal), b291 th 134260 (optiBPO named as the client's previous provider; not flagged). Totals: 299/443 (67.5%), 13,455 threads |
| 2026-12-09 | wave 31: b299–b308 | 450/450 valid, no repairs; evidence 249/249 verbatim | 119–143k tokens per batch, no spend limit hit (20 agents this window). 3,695 digest messages from 1,515 HubSpot emails. Staging: 266 threads re-ordered by UTC; 0 pasted Cloudstaff blocks. No stray files left (b307 listed `out\` but opened nothing). Competitor flags (4): b299 th 125044 (subcontract ended, moving to an Employer of Record provider), b304 th 140293 (staff member asked about working directly for the client), b304 th 141896 (estimator role to be filled locally), b307 th 101571 (client declines a replacement and "will try a different company"). Agents' usual doubts: add_staff when the role isn't stated as new, and outcome when same-day order is unclear. Totals: 309/443 (69.8%), 13,905 threads |
| 2026-12-09 | wave 32: b309–b318 | 450/450 valid, no repairs; evidence 260/260 verbatim | 107–150k tokens per batch; no spend limit hit after 30 agents this window. 3,589 digest messages from 1,487 HubSpot emails. Staging: 262 threads re-ordered by UTC; 0 pasted Cloudstaff blocks. b312 ended with a trailing blank line; `status` accepts it. Competitor flags (1): b310 th 69989 (client hires onsite instead; the agent doubts it is an existing client). Worth a look, not flagged: b309 th 91352 (marked price pushback only; the agent thought it could be competitor), b315 th 126429 (client says it will disengage if the staff member declines a role transfer). Totals: 319/443 (72%), 14,355 threads |
| 2026-12-10 | wave 33: b319–b328 | 450/450 valid, no repairs; evidence 236/236 verbatim | 113–144k tokens per batch, no spend limit hit (first wave this window). Staging: 258 threads re-ordered by UTC; 0 pasted Cloudstaff blocks. No stray files (b326 and b328 listed `out\` but changed nothing). Competitor flags worth a look: b322 th 48490 (client will look to Sikich's India team for future offshore needs; current team unchanged), b321 th 72576 (Cloudstaff says a staffer left for direct employment with the client; the client denies it). Not flagged, borderline: b324 th 100689 (local hire vs offshore, unclear if an existing client). Agents' usual doubts: add_staff (new role? existing client?) and outcome when same-day order is unclear. Totals: 329/443 (74%), 14,805 threads |
| 2026-12-10 | wave 34: b329–b338 | 450/450 valid, no repairs; evidence 288/288 verbatim (including b333 th 66187, whose quote the agent fixed after its own check) | 111–144k tokens per batch; no spend limit hit after 20 agents this window. Staging: 267 threads re-ordered by UTC; 1 pasted Cloudstaff block marked. No stray files (b333 listed `out\` but opened nothing). Competitor flags worth a look: b329 th 98314 (Go Team cost comparison), th 67086 ("other agency" remark, maybe not an existing client), th 2199 (onshore hire); b331 th 82284 (from a staffer's quoted text); b335 th 88090 ("other outsourced providers", borderline). Not flagged, worth a look: b338 th 101331 (role also posted with "CTC"), th 142296 (reason staff_performance, but the client says the offshore model isn't working); b330 th 142373 (reason staff_performance vs competitor). Reduce-reason gaps seen in this wave and wave 33 (b331 th 8116, b338 th 142296) feed the open category question to the user. Totals: 339/443 (76.5%), 15,255 threads |
| 2026-12-10 | **brief change from b339 + reduce_reason re-check of b000–b338 (user decisions)** | Re-check: 676 reduce_staff threads, 16 batches (r00–r15), all on original text, all valid, every quote verbatim. Applied: 132 of 676 reasons changed (80% unchanged); `merge` re-run (15,255 threads) | See "Re-checking reduce_reason" above. New vs old: not_stated 261 → 215, other 27 → 11, resigned_not_replaced 0 → 40 (35 of them were not_stated), service_or_billing_dissatisfaction 0 → 24 (12 were other), client_business_change 69 → 56 (17 bare "business reasons" now not_stated). Scrubbed vs original text on the same 270 threads (r00–r05, older brief without the business-reasons rule): 90% agree. Median confidence 0.85, 36 below 0.5. Recurring doubts: restructure vs client_business_change; clients dropping offshore staffing while also complaining about staff (142296 "other", 142373 staff_performance; the onshore wording should make them moving_to_competitor_or_inhouse); a cancellation right after an invoice problem with no reason given (27896 service_or_billing vs 15188 not_stated). Disengagement-form fields ("SELECT BUSINESS REASON:: Business Slow Down") sometimes appear in the threads; PB4108 holds them in full. Two agents wrote a UTF-8 BOM; `reasons status/apply` now read utf-8-sig |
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
- `complaint_emails.py <full_run>`: the email in each complaint thread where the client complains (`--signal` works for any signal).
- Add the outputs to `export.py`. The explorer already shows them (`--labels`, since 2026-12-07).
