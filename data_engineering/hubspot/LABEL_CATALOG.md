# HubSpot email thread labels: data catalog

Each row is one email thread between Cloudstaff and a client, labelled by an LLM against brief v2.1
(`full_run/brief_original.md`). One thread gets exactly one topic and subtopic, plus any number of signals.

Counts come from the complete run (443 of 443 batches, `labels.parquet` merged 2026-12-15): **19,907 threads**.
The % is the share of all labelled threads. The group1 full-text relabel (if run) will change the numbers
slightly but not the categories.

## Fields

| Field | Type | Allowed values | Notes |
|---|---|---|---|
| topic | category, 1 per thread | 14 topics (below) | The main subject |
| subtopic | category, 1 per thread | depends on topic (below) | Each topic also has `other` |
| topic_2 | category or null | same 14 topics | Second topic only when the thread clearly covers two; set on 29% of threads |
| suggested_topic | free text or null | 2–4 words | Only when topic = `other` |
| stage | category | 7 values | Where the client relationship is in this thread |
| outcome | category | 6 values | How the thread ends, judged from the last substantive message |
| signals | multi-select list | 14 values | Can be empty; 62% of threads have none |
| evidence | object | signal → quote (≤15 words, verbatim) | One quote per signal |
| signal_emails | object | signal → list of {n, quote} | Every message that shows the signal, oldest first |
| praise_target | category or null | staff, cloudstaff, both | Only when `praise` is in signals |
| reduce_reason | category or null | 10 values | Only when `reduce_staff` is in signals |
| staff_involved | list | emails or full names | The offshore staff the thread is about, not AMs or recruiters |
| client_sentiment | category | positive, neutral, negative, mixed | The client's overall tone |
| nature | category | 6 values | What kind of conversation it really is |
| summary | text | ≤25 words | What it is about and how it ends |
| confidence | number | 0–1 | The labeller's own confidence |
| client_status | category (from records, not the LLM) | 5 values (below) | Whether the company was a Cloudstaff client when the thread started; added by `merge` |
| batch … cp_praise | provenance (from records) | see Provenance below | Which labelling regime each row came from |

## Topics and subtopics

| Topic | Definition | Threads | % |
|---|---|---:|---:|
| recruitment | Finding, interviewing and selecting candidates; job requests | 3,494 | 17.6 |
| billing | Invoices, payments, credits, rates, price changes, suspension for non-payment | 2,894 | 14.5 |
| attendance_leave | Absences, leave, lateness, schedules, overtime, home outages | 2,648 | 13.3 |
| onboarding_it | New-starter setup, start dates, equipment, IT access, systems | 2,409 | 12.1 |
| compensation_rewards | Staff salary, bonus, pay rise, incentives, budget approvals | 1,917 | 9.6 |
| account_management | Check-ins, new contacts, meetings, feedback, NPS, planning | 1,784 | 9.0 |
| offboarding_disengagement | Staff leaving, resignation, termination, replacement, reductions, contract end | 1,299 | 6.5 |
| contract_sow | Contracts, schedules of work, agreements, renewals, terms | 787 | 4.0 |
| sales_prospecting | Selling to a prospect or an existing client: new roles, proposals, pricing | 721 | 3.6 |
| hr_staff_welfare | Staff wellbeing, HR matters, staff queries, government IDs, benefits, events | 685 | 3.4 |
| staff_performance | Work quality, coaching, incident reports, reviews | 618 | 3.1 |
| other | None of the above; see suggested_topic | 358 | 1.8 |
| staff_work_output | The staff member's own day-to-day work for the client | 184 | 0.9 |
| training_development | Training, courses, upskilling | 109 | 0.5 |

### Subtopics

| Topic | Subtopic | Threads | % |
|---|---|---:|---:|
| recruitment | candidates_and_interviews | 1,497 | 7.5 |
|  | offer_and_start_date | 974 | 4.9 |
|  | new_role_request | 599 | 3.0 |
|  | role_on_hold_or_cancelled | 213 | 1.1 |
|  | replacement_hire | 182 | 0.9 |
|  | other | 29 | 0.1 |
| billing | invoice_query | 692 | 3.5 |
|  | credit_or_refund | 571 | 2.9 |
|  | disputed_charge | 493 | 2.5 |
|  | late_or_missed_payment | 462 | 2.3 |
|  | invoice_contacts_or_setup | 269 | 1.4 |
|  | suspension_notice | 243 | 1.2 |
|  | other | 110 | 0.6 |
|  | price_change | 54 | 0.3 |
| attendance_leave | leave_request | 780 | 3.9 |
|  | absence_or_sick | 514 | 2.6 |
|  | holidays | 470 | 2.4 |
|  | lateness_or_schedule | 384 | 1.9 |
|  | other | 252 | 1.3 |
|  | power_or_internet_outage | 141 | 0.7 |
|  | overtime | 107 | 0.5 |
| onboarding_it | system_access | 885 | 4.4 |
|  | start_setup | 671 | 3.4 |
|  | equipment | 553 | 2.8 |
|  | it_issue_or_outage | 262 | 1.3 |
|  | other | 38 | 0.2 |
| compensation_rewards | pay_rise | 977 | 4.9 |
|  | bonus_or_incentive | 707 | 3.6 |
|  | salary_or_payroll_query | 168 | 0.8 |
|  | other | 65 | 0.3 |
| account_management | meeting_scheduling | 758 | 3.8 |
|  | new_contact | 393 | 2.0 |
|  | check_in_or_review | 241 | 1.2 |
|  | other | 234 | 1.2 |
|  | feedback_or_nps | 101 | 0.5 |
|  | account_planning | 57 | 0.3 |
| offboarding_disengagement | client_ends_staff | 632 | 3.2 |
|  | staff_resignation | 359 | 1.8 |
|  | reduce_headcount | 95 | 0.5 |
|  | replacement_of_leaver | 78 | 0.4 |
|  | other | 69 | 0.3 |
|  | contract_ending | 66 | 0.3 |
| contract_sow | new_contract_or_sow | 365 | 1.8 |
|  | amendment_or_terms | 300 | 1.5 |
|  | other | 76 | 0.4 |
|  | notice_or_termination_terms | 26 | 0.1 |
|  | renewal | 20 | 0.1 |
| sales_prospecting | new_prospect | 338 | 1.7 |
|  | proposal_or_quote | 134 | 0.7 |
|  | expansion_discussion | 118 | 0.6 |
|  | new_role_pricing | 109 | 0.5 |
|  | other | 22 | 0.1 |
| hr_staff_welfare | events_or_engagement | 350 | 1.8 |
|  | benefits | 109 | 0.5 |
|  | wellbeing | 78 | 0.4 |
|  | documents_and_ids | 73 | 0.4 |
|  | other | 43 | 0.2 |
|  | staff_query | 32 | 0.2 |
| staff_performance | coaching_or_review | 288 | 1.4 |
|  | quality_concern | 156 | 0.8 |
|  | incident_or_misconduct | 137 | 0.7 |
|  | praise | 32 | 0.2 |
|  | other | 5 | 0.0 |
| staff_work_output | task_or_report | 134 | 0.7 |
|  | work_query | 27 | 0.1 |
|  | handover | 17 | 0.1 |
|  | other | 6 | 0.0 |
| training_development | training_request | 79 | 0.4 |
|  | training_progress | 21 | 0.1 |
|  | other | 9 | 0.0 |
| other | other | 358 | 1.8 |

Threads in `other` are mostly one-offs. The most frequent suggested_topic values are event sponsorship (11),
client visit logistics or travel (12 across a few spellings) and staff travel arrangements (4).

## Signals (multi-select)

A thread can carry several signals. Each one needs a verbatim quote, and the right person must be the one
writing: client signals come from the client, and staff_concern comes from the staff member.

| Signal | Definition | Threads | % |
|---|---|---:|---:|
| complaint | The client is unhappy with Cloudstaff's service, a staff member, billing or a process, and says so | 2,496 | 12.5 |
| urgent_request | The client marks something urgent, ASAP or for today | 1,228 | 6.2 |
| staff_performance_issue | Concern about a staff member's work quality or conduct | 1,036 | 5.2 |
| add_staff | An existing client asks for, approves or confirms more headcount: a new role, an extra seat or a quote for one. Not replacements, cover, transfers from another provider, or a prospect's first role | 1,022 | 5.1 |
| payment_problem | An overdue invoice, a failed or bounced payment, or suspension for non-payment | 980 | 4.9 |
| price_or_cost_pushback | The client questions or resists price, rates, the cost of a pay rise, or fees | 910 | 4.6 |
| reduce_staff | The client ends, cuts or won't replace staff, or ends or won't renew the contract. A resignation counts only if the client says it won't replace the person | 898 | 4.5 |
| staff_attendance_issue | Concern about absence, lateness, unplanned leave or outages | 847 | 4.3 |
| replacement_staff | Hiring someone to replace a leaver (headcount stays the same) | 708 | 3.6 |
| praise | The client praises Cloudstaff or a staff member | 658 | 3.3 |
| escalation_to_management | The issue goes to a manager or director on either side, or the client asks for that | 299 | 1.5 |
| competitor_or_insourcing | An existing client's work leaves or may leave: another provider, in-house or onshore, hiring the staff member directly, looking elsewhere, or quoting a cheaper competitor. Not a prospect comparing vendors, and not a move from another provider to Cloudstaff | 164 | 0.8 |
| staff_concern | The staff member raises a problem: equipment, internet, pay, workload, treatment, or a concern on the client's behalf | 118 | 0.6 |
| notice_period_dispute | The client disputes or pushes back on the notice period or its charges (e.g. the 90-day billable notice). Not a plain question about dates | 79 | 0.4 |
| *(none)* |  | 12,270 | 61.6 |

### praise_target (when praise)

| Value | Meaning | Threads |
|---|---|---:|
| staff | The offshore staff member(s) placed with the client | 456 |
| cloudstaff | Cloudstaff itself: AM, recruiter, IT, HR, billing, the service | 157 |
| both | Both | 45 |

### reduce_reason (when reduce_staff)

The client's own stated reason wins. A bare "business reasons" counts as not_stated.

| Value | Meaning | Threads |
|---|---|---:|
| not_stated | The thread gives no reason | 284 |
| staff_performance | Unhappy with that staff member's work, conduct or attendance | 258 |
| restructure | The client reorganises its team or roles | 86 |
| client_business_change | Lost work, sold, closing, less demand | 74 |
| moving_to_competitor_or_inhouse | The work goes to another provider, in-house or onshore, or a direct hire | 52 |
| resigned_not_replaced | A staff member left and the client won't replace them, with no other reason given | 52 |
| service_or_billing_dissatisfaction | Unhappy with Cloudstaff itself: service, invoices, charges, notice terms | 28 |
| work_ended | The project finished, or the role was temporary | 25 |
| cost_or_budget | Cost, budget or cash flow | 24 |
| other | Fits none of the above | 15 |

## Thread context fields

### stage

| Value | Threads | % |
|---|---:|---:|
| steady_state | 7,798 | 39.2 |
| recruitment | 3,209 | 16.1 |
| issue_or_escalation | 2,287 | 11.5 |
| onboarding | 2,262 | 11.4 |
| admin_only | 2,159 | 10.8 |
| offboarding | 1,365 | 6.9 |
| sales | 827 | 4.2 |

### outcome

The labeller takes the first value that fits, in this order:

| Value | Meaning | Threads | % |
|---|---|---:|---:|
| resolved | Answered or fixed; nothing left to do | 7,256 | 36.4 |
| moved_to_call_or_meeting | Ends by setting up or pointing to a call or meeting | 2,023 | 10.2 |
| awaiting_cloudstaff | The client asked for something and no Cloudstaff answer follows | 2,996 | 15.0 |
| awaiting_client | Cloudstaff asked the client for something and no client answer follows | 2,251 | 11.3 |
| in_progress | Next steps agreed and under way; nobody is waiting on a reply | 5,076 | 25.5 |
| unclear |  | 305 | 1.5 |

### client_sentiment

| Value | Threads | % |
|---|---:|---:|
| neutral | 10,114 | 50.8 |
| positive | 6,097 | 30.6 |
| negative | 2,095 | 10.5 |
| mixed | 1,601 | 8.0 |

### nature

| Value | Meaning | Threads | % |
|---|---|---:|---:|
| client_conversation | A real exchange with the client | 17,195 | 86.4 |
| mixed |  | 1,577 | 7.9 |
| staff_member_writing | The offshore staff member is writing, often as "Cloudstaff staff" | 685 | 3.4 |
| automated_or_notifications | System or notification emails | 227 | 1.1 |
| vendor_or_third_party |  | 143 | 0.7 |
| mostly_internal_cloudstaff |  | 80 | 0.4 |

## client_status (from records)

Joins the thread's matched client (`clients.py`) to MyStaff's first and last staff engagement dates and
compares them with the thread's first message. All 19,907 labelled threads have a matched client.

| Value | Meaning | Threads |
|---|---|---:|
| existing_client | First staff started on or before the thread began (and had not all left) | 17,558 |
| prospect_at_time | The client's first staff started after the thread began | 1,504 |
| former_client | Every staff member had left before the thread began | 613 |
| never_staffed | A MyStaff client record that has never had staff | 232 |
| unmatched | No MyStaff client for the domain | 0 |

Of the 711 sales_prospecting threads, 360 are existing clients, 234 prospects at the time, 98 never staffed
and 29 former clients. new_prospect: 136 prospects at the time vs 118 existing clients, so about half of
the "new prospect" calls are on companies that were already clients (often a new division or contact).

## Provenance (from records, added by `merge` from 2026-12-15)

The 19,907 labels come from several labelling regimes. Use these columns to mask what a regime never asked,
or to compare regimes. `thread_sample.py freeze` snapshots the table (`work/datasets/labels_v1.parquet` plus
`labels_v1.manifest.json`; re-frozen 2026-12-16 with 665 of 1,548 group1 threads relabelled).

| Field | Meaning |
|---|---|
| batch, batch_num | Main-run batch (b000–b442) the thread was first labelled in |
| brief_version | `v2.1_pre_b050` (b000–b049, scrubbed, old competitor wording), `v2.1_scrubbed` (b050–b119), `v2.1_original` (b120–b278, original text), `v2.1_utc` (b279–b338, UTC order, pasted emails marked), `v2.2` (b339–b368), `v2.3` (b369–b442, signal_emails, reply-link order), `v2.3_fulltext` (group1 full relabel g001–g090), `v3.0_fulltext` (brief v3 on full text: group1 from g091, short_two_way s01–s35) |
| label_source | `main_run`, `fulltext_relabel` (group1: replaces the main-run record), `fulltext_label` (short_two_way: the thread's first label) |
| schema_version | `v3.0` on rows labelled on brief v3, else null (v2). On v3 rows `subtopic` is in v3 terms, `signals` may hold `churn_threat`, `complaint_target` / `complaint_severity` are set when complaint is, and `stage` / `outcome` / `staff_involved` come from the main-run digest record (group1) or are null / [] (short_two_way). `schema_v3.from_v2` passes these rows through unmasked |
| input_mode | `scrubbed_digest`, `original_digest`, `fulltext` |
| has_notice_period_dispute | The regime asked `notice_period_dispute` (b339+ or full-text relabel). Elsewhere treat the signal as unknown, not absent |
| has_signal_emails | The record carries `signal_emails` (b369+ or full-text relabel) |
| reduce_reason_rechecked, praise_target_rechecked | b000–b338 values re-checked on original text (2026-12-10) |
| digest_hid_messages | In group1: the digest hid whole messages. With `label_source == "main_run"` the label was made on incomplete text |
| cp_checked, cp_complaint, cp_praise | The cp backfill's full-text verdict on complaint / praise (1,598 threads). **Applied to `signals` by `merge` (from 2026-12-15, user decision)**, precedence fulltext_relabel > cp_backfill > main_run: 25 complaint and 11 praise dropped, 10 complaint and 85 praise added (evidence from `signal_messages.parquet`; an added praise gets `praise_target_source` = derived). `label_source` stays `main_run` for these |
| cp_override | A hand spot-check overrode the cp verdict (`fulltext/cp_overrides.json`, reasons in `work/validation/cp_praise_spotcheck.csv`): 26 of the 85 cp praise additions were not applied (21 courtesy thanks only, 3 positive words used in a dismissal, 2 written by Cloudstaff). Net praise added: 59 |

## Schema v3 and the training table (from 2026-12-15)

The v3 taxonomy lives in `schema_v3.py` (`python schema_v3.py brief --mode full` prints it). Changes from v2 that
matter when reading labels:
- `churn_threat` is new (account-level exit risk); `complaint_target` (staff / cloudstaff / both) and
  `complaint_severity` (routine_friction / severe_escalation) replace the 3-level severity; 7 new subtopics.
- `outcome`, `stage` and `staff_involved` are no longer asked of the model (`staff_involved` comes from
  `staff_mentions.py`).
- `complaint` co-fires with the issue signals; `any_client_friction` = complaint or any staff / price / payment
  issue signal.

`schema_v3.from_v2` maps every v2 row; fields v2 never asked are masked. `build_training_table.py` writes
`work/datasets/train_v1.parquet` with `y_*` (v3 labels), `f_*` (features), `mask_*` (True = leave this label out),
`split` and `temporal_holdout`; its docstring lists every mask and why.

## Known data issues

- **topic_2 (fixed 2026-12-14).** 5 threads had a subtopic name in topic_2: offer_and_start_date (3),
  credit_or_refund (1) and holidays (1). Each was a subtopic of the thread's own main topic, so topic_2 was
  set to null (logged in repairs.log). The validator now rejects any topic_2 that isn't a topic.
- **Prospect vs existing client** is judged by the agents from the email text. `client_status` (above) is
  the record-based check. 91 of 1,022 add_staff threads (9%) and 19 of 164 competitor_or_insourcing threads
  are on companies that were not clients yet (or no longer) when the thread started; filter on
  `client_status == "existing_client"` for growth and churn work. Caveat: a client's first staff start date
  can fall a few weeks after it signed, so threads during its first recruitment show as prospect_at_time.
- **Churn risk is not a label.** It is meant to be worked out later from signals, reduce_reason, sentiment
  and outcome.
