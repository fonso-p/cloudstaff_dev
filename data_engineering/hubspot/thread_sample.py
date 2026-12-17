"""LLM reading of a sample of useful threads, to test the subject-line topic rules and find what
the categories miss. Run by in-session Claude agents (no API key), like complaints.py.

    python thread_sample.py prep  --work <scratch> --out <work>/tsample [--n 400] [--batches 8] [--brief v2]
                                  [--reuse <old>/sample.parquet [--ids ids.txt]]
        writes brief.md, batches/bNN.jsonl (one thread digest per line), sample.parquet
        (then run scrub.py on batches/ and give agents the scrubbed copies)
    (agents read brief.md + one batch, write out/bNN.jsonl)
    python thread_sample.py merge --out <work>/tsample
        validates, joins to the rule labels, prints rule-vs-LLM agreement and what the LLM found,
        writes labels.parquet (in the full run also the provenance columns: batch, brief_version, input_mode,
        has_notice_period_dispute, has_signal_emails, re-check flags, digest_hid_messages, cp_*)
    python thread_sample.py freeze --out <work>/full_run [--name labels_v1] [--note ...] [--force]
        snapshot labels.parquet to <work>/datasets/<name>.parquet + <name>.manifest.json
    python thread_sample.py compare --out <work>/tsample --other out_haiku
        agreement of a second model's labels (e.g. Haiku) with the reference labels in out/
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "explorer"))
from clients import load_clients  # noqa: E402
from prep_explorer import trim_sig  # noqa: E402

TOPICS = {
    "recruitment": "finding / interviewing / selecting candidates for the client, job requests",
    "onboarding_it": "new starter setup, start dates, equipment, IT access, systems",
    "attendance_leave": "absences, leave, lateness, schedules, overtime, outages at the staff member's home",
    "staff_performance": "quality of work, coaching, incident reports, reviews of the staff member",
    "compensation_rewards": "staff salary, bonus, pay rise, incentives, budget approvals for staff",
    "billing": "invoices, payments, credits, rates, price changes, account suspension for non-payment",
    "contract_sow": "contracts, schedules of work, agreements, renewals, terms",
    "offboarding_disengagement": "staff leaving, resignation, termination, replacement, reducing staff, ending the contract",
    "account_management": "relationship check-ins, introductions of a new contact, meetings, feedback, NPS, planning",
    "training_development": "training, courses, upskilling of staff",
    "staff_work_output": "the staff member's own day-to-day work (reports, tasks for the client's business)",
    "sales_prospecting": "selling Cloudstaff to a prospect or an existing client (new roles, proposals, pricing)",
    "hr_staff_welfare": "staff wellbeing, HR matters, staff queries, government IDs, benefits, events",
    "other": "none of the above (describe it in suggested_topic)",
}
STAGES = ["sales", "recruitment", "onboarding", "steady_state", "issue_or_escalation", "offboarding", "admin_only"]
OUTCOMES = ["resolved", "in_progress", "awaiting_cloudstaff", "awaiting_client", "moved_to_call_or_meeting", "unclear"]
SIGNALS = ["complaint", "escalation_to_management", "praise", "add_staff_or_role", "reduce_or_end_staff",
           "price_or_cost_pushback", "payment_problem", "staff_performance_issue", "staff_attendance_issue",
           "churn_risk", "urgent_request"]
SENTIMENT = ["positive", "neutral", "negative", "mixed"]
NATURE = ["client_conversation", "mostly_internal_cloudstaff", "staff_member_writing", "vendor_or_third_party",
          "automated_or_notifications", "mixed"]
KEYS = ["th", "topic", "topic_2", "suggested_topic", "stage", "outcome", "signals", "client_sentiment", "nature",
        "summary", "confidence"]

BRIEF = f"""# Brief: label an email thread between Cloudstaff and a client

Cloudstaff places offshore staff (mostly in the Philippines) with client businesses. Each input line is
ONE email thread, rebuilt from logged emails: `messages` lists every message oldest first, with who wrote it
(`from`: Cloudstaff / client / other / unknown, plus the sender) and the text (quoted history and most
signatures removed; long texts are cut). Read the whole thread, then label it.

Labels (one JSON object per thread, keys exactly as below):
- "th": copy from input
- "topic": the main subject, one of {list(TOPICS)}
  {json.dumps(TOPICS, indent=1)}
- "topic_2": a second, different topic if the thread clearly covers two, else null (never the same as "topic")
- "suggested_topic": when topic is "other", a short name for what it is (2-4 words); else null
- "stage": where the client relationship is in this thread, one of {STAGES}
- "outcome": how the thread ends, one of {OUTCOMES}
  (awaiting_cloudstaff = the client's last request has no Cloudstaff answer in the thread)
- "signals": list (may be empty) from {SIGNALS}
- "client_sentiment": the client's tone overall, one of {SENTIMENT}
- "nature": what kind of conversation this really is, one of {NATURE}
  (staff_member_writing = the offshore staff member is writing, often from a client email address)
- "summary": one plain sentence, max 25 words, what the thread is about and how it ends
- "confidence": 0-1

Judge from the content, not just the subject line. Write JSONL, one line per input line, same order.
"""


# ---------------------------------------------------------------- brief v2 (2026-12-03)
# Changes from v1: a subtopic per topic; precise definitions of add / reduce staff with a separate
# replacement signal; churn_risk is no longer asked for (churn_risk() derives it from the labels); outcome
# decided by a fixed order of checks; a short evidence quote for every signal; Cloudstaff staff writing
# from a client address are labelled "Cloudstaff staff (...)" by scrub.py.
SUBTOPICS = {
    "recruitment": ["new_role_request", "candidates_and_interviews", "offer_and_start_date", "role_on_hold_or_cancelled", "replacement_hire"],
    "onboarding_it": ["start_setup", "equipment", "system_access", "it_issue_or_outage"],
    "attendance_leave": ["leave_request", "absence_or_sick", "lateness_or_schedule", "overtime", "power_or_internet_outage", "holidays"],
    "staff_performance": ["quality_concern", "coaching_or_review", "incident_or_misconduct", "praise"],
    "compensation_rewards": ["pay_rise", "bonus_or_incentive", "salary_or_payroll_query"],
    "billing": ["invoice_query", "disputed_charge", "late_or_missed_payment", "credit_or_refund", "price_change", "suspension_notice", "invoice_contacts_or_setup"],
    "contract_sow": ["new_contract_or_sow", "renewal", "amendment_or_terms", "notice_or_termination_terms"],
    "offboarding_disengagement": ["staff_resignation", "client_ends_staff", "reduce_headcount", "contract_ending", "replacement_of_leaver"],
    "account_management": ["check_in_or_review", "new_contact", "feedback_or_nps", "meeting_scheduling", "account_planning"],
    "training_development": ["training_request", "training_progress"],
    "staff_work_output": ["task_or_report", "work_query", "handover"],
    "sales_prospecting": ["new_role_pricing", "proposal_or_quote", "expansion_discussion", "new_prospect"],
    "hr_staff_welfare": ["wellbeing", "documents_and_ids", "benefits", "events_or_engagement", "staff_query"],
    "other": [],
}
for _v in SUBTOPICS.values():
    _v.append("other")
SIGNALS_V2 = ["complaint", "escalation_to_management", "praise", "add_staff", "replacement_staff", "reduce_staff",
              "price_or_cost_pushback", "payment_problem", "staff_performance_issue", "staff_attendance_issue",
              "urgent_request", "staff_concern", "competitor_or_insourcing",
              "notice_period_dispute"]   # notice_period_dispute: from b339 (user decision 2026-12-10)
KEYS_V2 = ["th", "topic", "subtopic", "topic_2", "suggested_topic", "stage", "outcome", "signals", "evidence",
           "client_sentiment", "nature", "summary", "confidence"]
# v2.1 (2026-12-03, after the 20-batch pilot): staff_involved (placeholders, resolved to emails / CSID
# locally by merge), reduce_reason, the competitor_or_insourcing signal, and digest fixes (first + last
# messages of long threads, "(time unknown)", "Cloudstaff staff?", a follow-up note on unanswered threads)
KEYS_V21 = KEYS_V2 + ["staff_involved", "reduce_reason"]
# v2.2 (2026-12-10, user decision): praise_target, asked from b339; b000-b338 praise threads re-checked
# (full_run.py recheck praise ...). Records without the key are v2.1; merge then derives it (staff_involved).
PRAISE_TARGETS = ["staff", "cloudstaff", "both"]
PRAISE_FROM = 339
KEYS_V22 = KEYS_V21 + ["praise_target"]
# v2.3 (2026-12-11, user decisions): signal_emails, for EVERY signal the messages that show it (n + quote), so
# repeated complaints / praise are counted per email and one email can carry several signals. Asked from b369;
# b000-b368: threads with hidden messages are relabelled on full text, complaint and praise threads backfilled
# (fulltext.py). n = the digest message's `n`, which index.parquet's msg_no (or fulltext/index.parquet) maps
# to the HubSpot email.
SIGNAL_EMAILS_FROM = 369
KEYS_V23 = KEYS_V22 + ["signal_emails"]
# resigned_not_replaced and service_or_billing_dissatisfaction added 2026-12-10 (user decision), from b339;
# batches b000-b338 got their reasons relabelled with REASON_BRIEF (full_run.py reasons ...)
REDUCE_REASONS = ["cost_or_budget", "staff_performance", "client_business_change", "work_ended", "restructure",
                  "moving_to_competitor_or_inhouse", "service_or_billing_dissatisfaction", "resigned_not_replaced",
                  "not_stated", "other"]
REDUCE_REASON_HELP = {
    "cost_or_budget": "the client cites cost, budget or cash flow",
    "staff_performance": "the client is unhappy with that staff member's work, conduct or attendance",
    "client_business_change": "the client's own business changes: lost work, sold, closing, less demand",
    "work_ended": "the project or piece of work is finished, or the role was only temporary",
    "restructure": "the client reorganises its team or roles",
    "moving_to_competitor_or_inhouse": "the work goes to another provider, in-house or onshore, or the client "
                                       "hires the staff member directly",
    "service_or_billing_dissatisfaction": "the client is unhappy with Cloudstaff itself (service, support, "
                                          "responsiveness, invoices, charges, contract terms such as the notice "
                                          "period), not with the staff member's own work",
    "resigned_not_replaced": "a staff member resigned or left and the client chooses not to replace them, "
                             "and gives no other reason",
    "not_stated": "the thread does not say why",
    "other": "a reason that fits none of the above",
}
REDUCE_REASON_TEXT = "\n".join(f"    - {k}: {v}" for k, v in REDUCE_REASON_HELP.items())
PLACEHOLDER = re.compile(r"<(CS_STAFF|CS_PERSON)_\d+>")

BRIEF_V2 = f"""# Brief v2.1: label an email thread between Cloudstaff and a client

Cloudstaff places offshore staff (mostly in the Philippines) with client businesses. Each input line is
ONE email thread, rebuilt from logged emails: `messages` lists every message oldest first, with who wrote it
(`from`: Cloudstaff / Cloudstaff staff / client / other / unknown, plus the sender) and the text (quoted
history and most signatures removed; long texts are cut). "Cloudstaff staff" is an offshore staff member
writing from the address the client gave them ("Cloudstaff staff?" = probably one). Names, emails and
companies are replaced by placeholders such as <CS_PERSON_3>, <CS_STAFF_4>, <CLIENT_PERSON_7>,
<CLIENT_COMPANY>, <PERSON>; read them as people/companies.
- A time shown as "(time unknown)" means only the date was recorded: do not rely on the order of messages
  within that day.
- Long threads show the first messages and the last ones, with "[... N messages in between not shown]".
- Some threads have a "note": what happened OUTSIDE the thread (an email to the same contact under another
  subject, a call or meeting). Use it for "outcome": if Cloudstaff followed up with this contact or held a
  call/meeting, the client's last request is probably not unanswered.
Read the whole thread, then label it.

Labels: one JSON object per thread, keys exactly as below.
- "th": copy from input
- "topic": the main subject, one of {list(TOPICS)}
  {json.dumps(TOPICS, indent=1)}
- "subtopic": one of the subtopics of the chosen topic (or "other"):
  {json.dumps(SUBTOPICS, indent=1)}
- "topic_2": a second, different topic if the thread clearly covers two, else null (never the same as "topic")
- "suggested_topic": when topic is "other", a short name for what it is (2-4 words); else null
- "stage": where the client relationship is in this thread, one of {STAGES}
- "outcome": how the thread ends, one of {OUTCOMES}. Look at the LAST substantive message (ignore plain
  "thanks" / "noted") and take the FIRST of these that fits:
    1. resolved: the request is answered or the issue fixed, nothing is left to do
    2. moved_to_call_or_meeting: the thread ends by setting up or pointing to a call or meeting
    3. awaiting_cloudstaff: the client asked for something (question, request, complaint) and no Cloudstaff
       answer follows
    4. awaiting_client: Cloudstaff asked the client for something (decision, approval, document, feedback)
       and no client answer follows
    5. in_progress: next steps are agreed and under way (recruitment running, fix being worked on), and
       nobody is waiting on a specific reply
    6. unclear
- "signals": list (may be empty) from {SIGNALS_V2}. Only mark what the thread shows, not what might happen:
  - complaint: the CLIENT is unhappy with Cloudstaff's service, a staff member, billing or a process and says so
  - escalation_to_management: the issue is raised to a manager / director on either side, or the client asks to
  - praise: the client praises Cloudstaff or a staff member
  - add_staff: an EXISTING client asks for, approves or confirms MORE headcount than it has now: a new
    role, an extra person in an existing role, or a team expansion. This includes recruiting for a role the
    thread says is new, and the client asking for a quote or pricing for extra headcount (even before it
    approves). NOT a replacement for someone who left (that is replacement_staff), NOT temporary cover, NOT
    Cloudstaff offering extra staff that the client does not take up in the thread, NOT staff moving to
    Cloudstaff from another provider or from the client's own team (a transfer, not growth), NOT a new
    prospect's first role (that is sales)
  - replacement_staff: hiring or arranging someone to replace a staff member who left or is leaving
    (headcount stays the same)
  - reduce_staff: the client ends, cuts or will not replace staff, or ends / will not renew the contract, so
    headcount goes DOWN. A resignation counts only if the client says it will not replace the person
  - price_or_cost_pushback: the client questions or resists price, rates, a pay rise cost or fees
  - payment_problem: an invoice is overdue, a payment failed or bounced, or suspension for non-payment
  - staff_performance_issue: concern about a staff member's work quality or conduct
  - staff_attendance_issue: concern about absence, lateness, unplanned leave or outages
  - urgent_request: the client marks something as urgent / ASAP / today
  - staff_concern: a message from "Cloudstaff staff" raises a problem or dissatisfaction: their own
    equipment, internet, pay, workload or treatment, or a concern on the client's behalf about another staff
    member or Cloudstaff's service. (Use complaint only for the client's own people.)
  - competitor_or_insourcing: an EXISTING client's work is leaving, or may leave, Cloudstaff: it moves or
    threatens to move to another provider, brings the work in-house or onshore, hires a staff member
    directly, says it will look elsewhere, or quotes a cheaper competitor to push back on price.
    NOT a prospect comparing vendors before signing, NOT a partner organisation, NOT a client moving its
    team FROM another provider TO Cloudstaff (that is a win, not a risk)
  - notice_period_dispute: the client disputes, questions or pushes back on the notice period or the charges
    for it (e.g. the 90-day billable notice when staff leave or are ended): asks to shorten or waive it,
    refuses to pay it, or says it is unfair. NOT a plain question about a last day or notice date with no
    pushback
- "evidence": an object with one entry per signal in "signals": the signal -> a short quote (max 15 words)
  from the thread that shows it. {{}} when signals is empty
- "staff_involved": list of the placeholders (<CS_STAFF_n> or <CS_PERSON_n>, exactly as written) of the
  OFFSHORE staff members this thread is about: being hired, replaced, ended, praised, complained about, on
  leave, getting a pay rise, etc. Not the account managers, recruiters or billing people who are just
  writing. [] if none, or if they appear only as a generic <PERSON>
- "praise_target": when "praise" is in signals, who is praised, one of {PRAISE_TARGETS}; otherwise null.
  staff = the offshore staff member(s) placed with the client; cloudstaff = Cloudstaff itself (account
  manager, recruiter, IT, HR, billing, the service as a whole); both = both are praised
- "signal_emails": an object with one entry per signal in "signals": the signal -> EVERY message that shows
  it, oldest first, as a list of {{"n": <that message's n>, "quote": <a short quote, max 15 words, copied
  verbatim from that message>}}. Include each message where the signal is raised, repeated, chased or
  escalated (e.g. every message in which the client complains, every message that praises), following the
  signal's definition above for who must be writing; not text pasted from a Cloudstaff email, and not a
  message that only forwards or quotes an earlier one. One message can appear under several signals (e.g.
  praise and a complaint in the same email). Each signal's "evidence" quote must come from one of its
  messages. {{}} when signals is empty
- "reduce_reason": when "reduce_staff" is in signals, why, one of {REDUCE_REASONS}; otherwise null.
  The client's own stated reason wins: use resigned_not_replaced only when no other reason is given, and
  not_stated only when the thread gives no reason at all. A bare "business reasons" or "business decision"
  (or that tick-box on a disengagement form) with nothing more is not_stated.
{REDUCE_REASON_TEXT}
- "client_sentiment": the client's tone overall, one of {SENTIMENT}
- "nature": what kind of conversation this really is, one of {NATURE}
  (staff_member_writing = the offshore staff member is writing, often as "Cloudstaff staff")
- "summary": one plain sentence, max 25 words, what the thread is about and how it ends
- "confidence": 0-1

Judge from the content, not just the subject line. Do not guess churn risk; it is worked out later from
these labels. Write JSONL, one line per input line, same order.
"""


def churn_risk(signals: list, sentiment: str, subtopic: str | None = None, stage: str | None = None) -> str:
    """Churn risk from the labels (not asked of the model), as a transparent rule:
    high   = the client is cutting headcount or ending / not renewing the contract
    medium = a complaint or price pushback together with negative/mixed sentiment or an escalation,
             or a payment problem with negative sentiment, or a competitor / in-house mention by an
             existing client (not counted when the thread is sales / a new prospect comparing vendors)
    low    = any single warning sign (complaint, escalation, price pushback, payment problem,
             staff performance issue, negative sentiment)
    none   = otherwise"""
    s = set(signals or [])
    if stage == "sales" or subtopic in ("new_prospect", "new_role_pricing", "proposal_or_quote"):
        s.discard("competitor_or_insourcing")   # a prospect weighing vendors is not a client leaving
    neg = sentiment in ("negative", "mixed")
    if "reduce_staff" in s or "reduce_or_end_staff" in s or subtopic in ("client_ends_staff", "reduce_headcount", "contract_ending"):
        return "high"
    if ({"complaint", "price_or_cost_pushback"} & s and (neg or "escalation_to_management" in s)) \
            or ("payment_problem" in s and sentiment == "negative") or "competitor_or_insourcing" in s:
        return "medium"
    if {"complaint", "escalation_to_management", "price_or_cost_pushback", "payment_problem",
            "staff_performance_issue"} & s or sentiment == "negative":
        return "low"
    return "none"


# Original-text variant (user decision 2026-12-04): from wave 13 (b120) on, agents read the unscrubbed digest,
# with each sender's email in "from". staff_involved then holds emails (or full names) instead of placeholders.
_PH_OLD = """Names, emails and
companies are replaced by placeholders such as <CS_PERSON_3>, <CS_STAFF_4>, <CLIENT_PERSON_7>,
<CLIENT_COMPANY>, <PERSON>; read them as people/companies."""
_PH_NEW = """`from` shows the
sender's display name and, when logged, their email address in <...>. Text between "[Pasted Cloudstaff
email ...]" and "[End of pasted Cloudstaff email]", or between "[This text carries a Cloudstaff signature
...]" and "[End of Cloudstaff-signed text]", was written by Cloudstaff (or its staff), not by the sender
shown: never take it as the sender's words (for example, not as a client complaint or a client request)."""
_SI_OLD = """- "staff_involved": list of the placeholders (<CS_STAFF_n> or <CS_PERSON_n>, exactly as written) of the
  OFFSHORE staff members this thread is about: being hired, replaced, ended, praised, complained about, on
  leave, getting a pay rise, etc. Not the account managers, recruiters or billing people who are just
  writing. [] if none, or if they appear only as a generic <PERSON>"""
_SI_NEW = """- "staff_involved": list of the OFFSHORE staff members this thread is about: being hired, replaced, ended,
  praised, complained about, on leave, getting a pay rise, etc. Not the account managers, recruiters or
  billing people who are just writing. For each one give their email address exactly as shown in a `from`
  line if they sent a message in the thread, otherwise their full name as written (first and last name when
  the thread gives both). [] if none, or if only a role is mentioned ("the new hire")"""
# from b279 (2026-12-08): staged digests show UTC times and are sorted by them; from b369 (2026-12-11) the
# order follows reply links (who quoted whom) first, then times (msg_order.py)
_TM_OLD = """- A time shown as "(time unknown)" means only the date was recorded: do not rely on the order of messages
  within that day."""
_TM_NEW = """- Messages are in the order they were sent, worked out first from who replied to whom (each reply quotes
  the email before it) and then from the times. Times are in UTC, converted from each sender's local time.
  "(approx.)" means the time zone was guessed, so the time may be off by a few hours. "(placed by reply
  order)" means that time is earlier than a message above it, but the reply chain shows it came later:
  trust the order, not that time. "(time unknown)" means only the date was recorded; the message is still
  placed after the one it replies to, but its order among other messages of that day is less certain.
- The number `n` on each message identifies it: use it only for "signal_emails"."""
assert _PH_OLD in BRIEF_V2 and _SI_OLD in BRIEF_V2 and _TM_OLD in BRIEF_V2
BRIEF_V2_ORIGINAL = BRIEF_V2.replace(_PH_OLD, _PH_NEW).replace(_SI_OLD, _SI_NEW).replace(_TM_OLD, _TM_NEW)


def _staff_ok(x) -> bool:
    """A staff_involved entry: a placeholder (scrubbed waves) or an email / full name (original-text waves)."""
    return isinstance(x, str) and (bool(PLACEHOLDER.fullmatch(x)) or (0 < len(x.strip()) <= 80 and not x.startswith("<")))


def signal_emails_ok(se, signals: list) -> bool:
    """signal_emails: {signal: [{"n": int, "quote": str}, ...]}, one non-empty list per signal in signals."""
    return isinstance(se, dict) and set(se) == set(signals) and all(
        isinstance(v, list) and v and all(isinstance(x, dict) and set(x) == {"n", "quote"} and isinstance(x["n"], int)
                                          and isinstance(x["quote"], str) and x["quote"].strip() for x in v)
        for v in se.values())


def validate(d: dict) -> list[str]:
    """Schema errors of one label record; v1 or v2 by its keys."""
    v2 = "subtopic" in d
    v21 = "staff_involved" in d
    v22 = "praise_target" in d
    v23 = "signal_emails" in d
    keys, sigs = (((KEYS_V23 if v23 else KEYS_V22) if v22 else KEYS_V21) if v21 else KEYS_V2, SIGNALS_V2) if v2 else (KEYS, SIGNALS)
    errs = []
    if v23 and not signal_emails_ok(d.get("signal_emails"), d.get("signals") or []):
        errs.append("signal_emails")
    if v22:
        pt = d.get("praise_target")
        if ("praise" in (d.get("signals") or [])) != (pt is not None) or (pt is not None and pt not in PRAISE_TARGETS):
            errs.append("praise_target")
    if v21:
        si = d.get("staff_involved")
        if not isinstance(si, list) or not all(_staff_ok(x) for x in si):
            errs.append("staff_involved")
        rr = d.get("reduce_reason")
        if ("reduce_staff" in (d.get("signals") or [])) != (rr is not None) or (rr is not None and rr not in REDUCE_REASONS):
            errs.append("reduce_reason")
    if set(d) != set(keys):
        errs.append(f"keys {sorted(set(d) ^ set(keys))}")
    if d.get("topic") not in TOPICS:
        errs.append("topic")
    elif v2 and d.get("subtopic") not in SUBTOPICS[d["topic"]]:
        errs.append("subtopic")
    if d.get("topic_2") is not None and (d.get("topic_2") not in TOPICS or d.get("topic_2") == d.get("topic")):
        errs.append("topic_2")     # must be a different topic (2026-12-15: 19 records repeated the main topic)
    if d.get("stage") not in STAGES:
        errs.append("stage")
    if d.get("outcome") not in OUTCOMES:
        errs.append("outcome")
    if not isinstance(d.get("signals"), list) or any(x not in sigs for x in d.get("signals", [])):
        errs.append("signals")
    if v2 and (not isinstance(d.get("evidence"), dict) or set(d["evidence"]) - set(d.get("signals") or [])):
        errs.append("evidence")
    if d.get("client_sentiment") not in SENTIMENT:
        errs.append("sentiment")
    if d.get("nature") not in NATURE:
        errs.append("nature")
    return errs


CS_DISPLAY = re.compile(r"\(\s*[A-Za-z]{3,}\s*\)")   # Cloudstaff display names: "Anna (AnnaF) Flores"


def digest(msgs: pd.DataFrame, max_msg: int = 600, max_total: int = 6000, head: int = 2) -> tuple[list[dict], list[int]]:
    """Thread digest for the labeller, and the positions (in msgs) of the messages it shows.

    When the thread is too long, it keeps the first `head` messages and as many of the LAST messages as fit,
    with a marker for the middle, since how a thread ends decides its outcome. Messages whose time was not
    recorded (date only) show "(time unknown)". A client-address sender with a Cloudstaff-style display
    name but no roster match shows as "Cloudstaff staff?"."""
    items, rows, seen = [], [], set()
    for k, r in enumerate(msgs.itertuples()):
        t = re.sub(r"\n{2,}", "\n", trim_sig(r.own or "")).strip()[:max_msg]
        name = next((x for x in (r.from_name, r.from_email) if isinstance(x, str) and x.strip()), "?")
        dup = (str(r.from_email).lower(), re.sub(r"\W+", " ", t).strip().lower())
        if dup in seen:      # the same words from the same sender, logged again under another key
            continue
        seen.add(dup)
        rows.append(k)
        who = {"cloudstaff": "Cloudstaff", "client": "client", "client?": "client",
               "cs_staff": "Cloudstaff staff"}.get(r.party, r.party)
        if r.party in ("client", "client?") and CS_DISPLAY.search(str(r.from_name or "")):
            who = "Cloudstaff staff?"
        sent = pd.Timestamp(r.sent) if pd.notna(r.sent) else None
        date_only = bool(getattr(r, "sent_is_date_only", False)) or (sent is not None and sent.hour == 0 and sent.minute == 0)
        when = "" if sent is None else (f"{sent:%Y-%m-%d} (time unknown)" if date_only else f"{sent:%Y-%m-%d %H:%M}")
        items.append({"when": when, "from": f"{who} ({name})", "text": t})
    if sum(len(x["text"]) for x in items) <= max_total:
        return items, rows
    keep_head = list(range(min(head, len(items))))
    budget = max_total - sum(len(items[i]["text"]) for i in keep_head)
    tail = []
    for i in range(len(items) - 1, len(keep_head) - 1, -1):
        if budget - len(items[i]["text"]) < 0 and tail:
            break
        budget -= len(items[i]["text"])
        tail.append(i)
    tail.reverse()
    pos = keep_head + tail
    hidden = len(items) - len(pos)
    out = [items[i] for i in keep_head]
    if hidden:
        out.append({"when": "", "from": "", "text": f"[... {hidden} messages in between not shown]"})
    out += [items[i] for i in tail]
    return out, [rows[i] for i in pos]


def prep(args) -> None:
    W = args.work
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet")
    ms = pd.read_parquet(W / "signals" / "message_signals.parquet")
    names = load_clients().drop_duplicates("shortcode").set_index("shortcode").client_name
    if args.all:
        # full run: every worthwhile thread plus client threads with no Cloudstaff reply in the thread
        # (followup.py), shuffled so any first N batches are a random pilot. --append: only threads not
        # already in the run (e.g. after confirming unmatched domains), in new batches after the last one.
        from followup import unanswered_threads
        un = unanswered_threads(cat)
        short = cat.short_two_way if args.short_two_way and "short_two_way" in cat else pd.Series(False, index=cat.index)
        s = cat[cat.worthwhile | cat.thread_id.isin(un.thread_id) | short].copy()
        s["run_group"] = np.select([s.worthwhile, s.thread_id.isin(un.thread_id)], ["worthwhile", "unanswered"], "short_two_way")
        if args.append and (args.out / "sample.parquet").exists():
            s = s[~s.thread_id.isin(pd.read_parquet(args.out / "sample.parquet").thread_id)]
            if s.empty:
                sys.exit("no new threads to add")
        s = s.sample(frac=1, random_state=7)
        s["weight"] = 1.0
        args.batches = -(-len(s) // args.batch_size)
        alloc = s.run_group.value_counts()
    elif args.reuse:
        # the same threads as an earlier sample (thread ids are stable when steps 1-6 are re-run on the
        # same xlsx; the subject check below catches a mismatch), optionally only some of them
        s = pd.read_parquet(args.reuse)
        if args.ids:
            keep = {int(x) for x in Path(args.ids).read_text().split()}
            s = s[s.thread_id.isin(keep)]
        now = cat.set_index("thread_id").subjects.reindex(s.thread_id).str[:300].values
        same = (now == s.subjects.str[:300].values).mean()
        print(f"reusing {len(s)} threads; subjects unchanged for {same:.1%}")
        if same < 0.99:
            sys.exit("thread ids no longer match the earlier sample; rebuild from the same xlsx")
        alloc = s.topic.value_counts()
    else:
        w = cat[cat.worthwhile]
        sizes = w.topic.value_counts()
        alloc = (sizes / sizes.sum() * args.n).round().clip(lower=15).astype(int)
        alloc["other"] = max(alloc.get("other", 0), int(args.n * 0.2))
        alloc = alloc.clip(upper=sizes)
        s = pd.concat([w[w.topic == k].sample(v, random_state=11) for k, v in alloc.items()])
        s["weight"] = s.topic.map(sizes / alloc)
        s = s.sample(frac=1, random_state=5)
    m = ms[ms.thread_id.isin(s.thread_id)].copy()
    m["sent"] = pd.to_datetime(m.sent)
    m = m.sort_values(["thread_id", "sent", "pos"], ascending=[True, True, False])
    by = dict(tuple(m.groupby("thread_id")))
    out = args.out
    (out / "batches").mkdir(parents=True, exist_ok=True)
    (out / "out").mkdir(exist_ok=True)
    (out / "brief.md").write_text(BRIEF_V2 if args.brief == "v2" else BRIEF, encoding="utf-8")
    notes = {}
    if (W / "catalog" / "unanswered.parquet").exists():
        notes = pd.read_parquet(W / "catalog" / "unanswered.parquet").set_index("thread_id").note.to_dict()
    lines, index = [], []
    for r in s.itertuples():
        g = by.get(r.thread_id)
        msgs, pos = digest(g) if g is not None else ([], [])
        d = {"th": int(r.thread_id), "client": names.get(r.client, r.client), "subjects": r.subjects[:300]}
        if r.thread_id in notes:
            d["note"] = notes[r.thread_id]      # what happened outside the thread (followup.py); no personal data
        d["messages"] = msgs
        lines.append(d)
        # local link from each digest message back to the original email: mkey (sender + message key,
        # stable across re-exports) and the xlsx row of the HubSpot email it came from
        for i, p in enumerate(pos):
            index.append({"th": int(r.thread_id), "msg_no": i, "mkey": g.mkey.iat[p], "row": int(g.row.iat[p]),
                          "sent": g.sent.iat[p]})
    first = 0
    if args.all and args.append:
        old = sorted(int(p.stem[1:]) for p in (out / "batches").glob("b*.jsonl"))
        first = (old[-1] + 1) if old else 0
        args.batches = -(-len(s) // args.batch_size)
    # never sent to a model: holds sender addresses
    idx = pd.DataFrame(index)
    if args.append and (out / "index.parquet").exists():
        idx = pd.concat([pd.read_parquet(out / "index.parquet"), idx], ignore_index=True)
    idx.to_parquet(out / "index.parquet")
    width = 3 if args.all or args.batches > 99 else 2
    for b in range(args.batches):
        part = lines[b * args.batch_size:(b + 1) * args.batch_size] if args.all else lines[b::args.batches]
        with open(out / "batches" / f"b{first + b:0{width}d}.jsonl", "w", encoding="utf-8") as f:
            for d in part:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
    s = s.drop(columns=["subjects"]).assign(subjects=s.subjects.values)
    if args.append and (out / "sample.parquet").exists():
        s = pd.concat([pd.read_parquet(out / "sample.parquet"), s], ignore_index=True)
    s.to_parquet(out / "sample.parquet")
    print(f"{len(lines)} threads in {args.batches} batches from b{first:0{width}d}; allocation: {alloc.to_dict()}")


def read_labels(folder: Path) -> tuple[dict, list]:
    """Valid label records by thread id, and the invalid ones, from one agent output folder."""
    got, bad = {}, []
    for p in sorted(x for x in folder.glob("b*.jsonl") if re.fullmatch(r"b\d+", x.stem)):
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                bad.append((p.stem, "not json"))
                continue
            errs = validate(d)
            if errs:
                bad.append((p.stem, d.get("th"), ";".join(errs)))
            else:
                got[int(d["th"])] = d
    return got, bad


def compare(args) -> None:
    """Agreement of a second model's labels (--other folder) with the reference labels in out/."""
    out = args.out
    s = pd.read_parquet(out / "sample.parquet").set_index("thread_id")
    ref, _ = read_labels(out / args.ref)
    oth, bad = read_labels(out / args.other)
    print(f"{args.other}: valid {len(oth)} / {len(s)}; invalid {len(bad)}")
    for b in bad[:10]:
        print("  ", b)
    ids = sorted(set(ref) & set(oth))
    a = pd.DataFrame([ref[i] for i in ids]).set_index("th")
    b = pd.DataFrame([oth[i] for i in ids]).set_index("th")
    for x in (a, b):
        x["churn_risk"] = [churn_risk(sg, se, st) for sg, se, st in
                           zip(x.signals, x.client_sentiment, x.get("subtopic", pd.Series(None, index=x.index)))]
    wt = s.weight.reindex(ids)
    print(f"compared on {len(ids)} threads (reference = {args.ref}/)\n")
    rows = []
    for col in ("topic", "subtopic", "stage", "outcome", "client_sentiment", "nature", "churn_risk"):
        if col not in a or col not in b:
            continue
        eq = a[col] == b[col]
        rows.append({"field": col, "agree": eq.mean(), "agree_weighted": (eq * wt).sum() / wt.sum()})
    loose = (a.topic == b.topic) | (a.topic == b.topic_2) | (a.topic_2.notna() & (a.topic_2 == b.topic))
    rows.append({"field": "topic (main or second)", "agree": loose.mean(), "agree_weighted": (loose * wt).sum() / wt.sum()})
    print(pd.DataFrame(rows).round(3).to_string(index=False))
    print("\nsignals: reference count, other-model count, both, recall (other finds ref), precision")
    srows = []
    for sg in (SIGNALS_V2 if "subtopic" in a and "subtopic" in b else SIGNALS):
        ra = a.signals.map(lambda x: sg in x)
        rb = b.signals.map(lambda x: sg in x)
        both = (ra & rb).sum()
        srows.append({"signal": sg, "ref": int(ra.sum()), "other": int(rb.sum()), "both": int(both),
                      "recall": both / ra.sum() if ra.sum() else None, "precision": both / rb.sum() if rb.sum() else None,
                      "agree_yes_no": (ra == rb).mean()})
    print(pd.DataFrame(srows).round(2).to_string(index=False))
    print("\ntopic confusion (rows = reference, cols = other), disagreements only:")
    d = pd.crosstab(a.topic, b.topic)
    for t in d.index:
        off = {c: int(v) for c, v in d.loc[t].items() if c != t and v}
        if off:
            print(f"  {t:<26} -> {off}")


def client_status(j: pd.DataFrame) -> pd.Series:
    """Was the thread's company a Cloudstaff client when the thread started? From the matched client
    (clients.py, via signals.py) and MyStaff's first / last staff engagement dates:
      existing_client   first staff engaged on or before the thread's first message, and (if the client has
                        since emptied) the last disengagement is on or after it
      former_client     every staff member had left before the thread started
      prospect_at_time  matched to a MyStaff client whose first staff started after the thread began
      never_staffed     matched to a MyStaff client that has never had staff (a prospect record)
      unmatched         no MyStaff client for the domain (a prospect, vendor or unconfirmed domain)
    The agents judge prospect vs client from the text; this is the record-based check to compare against."""
    from clients import CLIENTS_CSV
    c = pd.read_csv(CLIENTS_CSV, usecols=["shortcode", "total_staff", "date_of_first_staff_engagement",
                                          "date_of_last_staff_disengagement"]).drop_duplicates("shortcode").set_index("shortcode")
    first_eng = pd.to_datetime(c.date_of_first_staff_engagement, errors="coerce")
    last_dis = pd.to_datetime(c.date_of_last_staff_disengagement, errors="coerce")
    emptied = pd.to_numeric(c.total_staff, errors="coerce").fillna(0) == 0
    start = pd.to_datetime(j["first"], errors="coerce").dt.tz_localize(None).dt.normalize()
    out = []
    for cl, t in zip(j.client, start):
        if not isinstance(cl, str) or cl not in c.index:
            out.append("unmatched")
        elif pd.isna(first_eng[cl]):
            out.append("never_staffed")
        elif pd.isna(t):
            out.append("existing_client")
        elif first_eng[cl] > t:
            out.append("prospect_at_time")
        elif emptied[cl] and pd.notna(last_dis[cl]) and last_dis[cl] < t:
            out.append("former_client")
        else:
            out.append("existing_client")
    return pd.Series(out, index=j.index)


# Labelling regimes of the full run, by main-run batch (FULL_RUN.md). Each later regime keeps the earlier changes.
#   v2.1_pre_b050   b000-b049  scrubbed text, the first competitor_or_insourcing wording (prospects comparing
#                              vendors still counted; brief_v2.1_until_b049.md)
#   v2.1_scrubbed   b050-b119  scrubbed text, tightened competitor definition
#   v2.1_original   b120-b278  original text (sender emails added), messages in logged order
#   v2.1_utc        b279-b338  UTC times and time order, pasted Cloudstaff emails marked
#   v2.2            b339-b368  notice_period_dispute, praise_target, two more reduce_reasons
#   v2.3            b369-b442  signal_emails, reply-link message order (msg_order.py)
#   v2.3_fulltext   group1 full relabels (fulltext.py g001-g090): v2.3 on every message in full
#   v3.0_fulltext   brief v3 on full text (schema_version "v3.0"): group1 from g091 (label_source
#                   fulltext_relabel) and the short_two_way threads s01.. (label_source fulltext_label)
REGIMES = [(0, "v2.1_pre_b050"), (50, "v2.1_scrubbed"), (120, "v2.1_original"), (279, "v2.1_utc"),
           (339, "v2.2"), (369, "v2.3")]
ORIGINAL_FROM = 120          # b000-b119 were read scrubbed
NOTICE_PERIOD_FROM = 339     # notice_period_dispute asked from here (not backfilled)
RECHECK_UPTO = 338           # reduce_reason and praise_target re-checked on original text for b000-b338


def cp_verdicts() -> dict[int, dict]:
    """th -> the cp backfill's record (complaint / praise true/false on full text), from batches that pass check."""
    import fulltext
    got = {}
    for name in sorted(n for n in fulltext.manifest() if n.startswith("c")):
        if fulltext.check_batch(name)[0] == "done":
            got.update({r["th"]: r for r in fulltext.read_out(name)})
    return got


def cp_effective(v: dict, th: int, ov: dict) -> dict:
    """A cp verdict with the spot-check overrides (fulltext/cp_overrides.json) applied."""
    o = ov.get(th, {})
    return {**v, **{s: o[s] for s in CP_SIGNALS if s in o}}


def apply_cp(out: Path, got: dict, source: dict) -> None:
    """Overlay the cp verdicts on complaint / praise in the main-run records, so labels.parquet agrees with
    signal_messages.parquet. Precedence fulltext_relabel > cp_backfill > main_run: a group1 relabel is never
    touched. An added signal gets its evidence quote from signal_messages.parquet (the cp rows; the cp output's
    own first quote if the table is older); a dropped one loses its evidence (and praise_target, which merge
    then leaves empty). An added praise gets praise_target from merge's fallback (source "derived")."""
    import fulltext
    ov = fulltext.cp_overrides()
    cp = {th: cp_effective(v, th, ov) for th, v in cp_verdicts().items()}
    sm = out / "signal_messages.parquet"
    quotes = {}
    if sm.exists():
        t = pd.read_parquet(sm, columns=["th", "signal", "quote", "source"])
        t = t[(t.source == "cp_backfill") & t.quote.notna()]
        quotes = t.drop_duplicates(["th", "signal"]).set_index(["th", "signal"]).quote.to_dict()
    n = {"added": {}, "dropped": {}}
    for th, v in cp.items():
        d = got.get(th)
        if d is None or source.get(th) == "fulltext_relabel":
            continue
        sigs = list(d.get("signals") or [])
        for sig in CP_SIGNALS:
            has, want = sig in sigs, bool(v.get(sig))
            if has == want:
                continue
            if want:
                sigs.append(sig)
                q = quotes.get((th, sig)) or next(iter((v.get("signal_emails") or {}).get(sig) or []), {}).get("quote")
                d.setdefault("evidence", {})[sig] = q
                n["added"][sig] = n["added"].get(sig, 0) + 1
            else:
                sigs.remove(sig)
                (d.get("evidence") or {}).pop(sig, None)
                (d.get("signal_emails") or {}).pop(sig, None) if isinstance(d.get("signal_emails"), dict) else None
                if sig == "praise" and "praise_target" in d:
                    d["praise_target"] = None
                n["dropped"][sig] = n["dropped"].get(sig, 0) + 1
        d["signals"] = sigs
    print(f"cp verdicts applied to {len(cp)} threads ({len(ov)} spot-check overrides): added {n['added']}, dropped {n['dropped']}")


CP_SIGNALS = ["complaint", "praise"]
FULLTEXT_SOURCES = ("fulltext_relabel", "fulltext_label")


def v3_row(r: dict, old: dict | None) -> dict:
    """A brief-v3 full-text record as a labels.parquet row. v3 fields as given (subtopic in v3 terms, plus
    complaint_target / complaint_severity, schema_version "v3.0"); `evidence` = each signal's first
    signal_emails quote. v3 never asks stage, outcome, suggested_topic or staff_involved: they come from the
    main-run digest record when there is one (group1), else null / [] (short_two_way). staff_involved is
    deterministic in v3 (staff_mentions.py) and outcome comes from ops data (PLAN.md)."""
    old = old or {}
    se = r.get("signal_emails") or {}
    return {
        "th": r["th"], "topic": r["topic"], "subtopic": r["subtopic"], "topic_2": r.get("topic_2"),
        "suggested_topic": None, "stage": old.get("stage"), "outcome": old.get("outcome"),
        "signals": list(r.get("signals") or []), "evidence": {k: v[0]["quote"] for k, v in se.items() if v},
        "client_sentiment": r["client_sentiment"], "nature": r["nature"], "summary": r["summary"],
        "confidence": r["confidence"], "staff_involved": list(old.get("staff_involved") or []),
        "reduce_reason": r.get("reduce_reason"), "praise_target": r.get("praise_target"), "signal_emails": se,
        "complaint_target": r.get("complaint_target"), "complaint_severity": r.get("complaint_severity"),
        "schema_version": "v3.0",
    }


def provenance(out: Path, label_source: pd.Series) -> pd.DataFrame:
    """Where each full-run label came from, so training and evaluation can mask what a regime never asked:
    batch, brief_version, input_mode, has_notice_period_dispute, has_signal_emails, the re-checks of
    reduce_reason / praise_target, whether the digest hid messages (group1) and the cp backfill's full-text
    complaint / praise verdicts (cp_*; not applied to `signals`)."""
    batch = {}
    for p in sorted((out / "out").glob("b*.jsonl")):
        if re.fullmatch(r"b\d+", p.stem):
            for line in open(p, encoding="utf-8"):
                if line.strip():
                    try:
                        batch.setdefault(int(json.loads(line)["th"]), p.stem)
                    except (json.JSONDecodeError, KeyError, ValueError):
                        pass
    idx = label_source.index
    pr = pd.DataFrame(index=idx)
    pr["batch"] = pd.Series(batch).reindex(idx)
    pr["batch_num"] = pr.batch.str[1:].astype("Int64")
    ft = label_source.isin(FULLTEXT_SOURCES)
    starts, names = zip(*REGIMES)
    regime = pd.cut(pr.batch_num.astype(float), [*starts, np.inf], right=False, labels=names).astype(object)
    pr["brief_version"] = np.where(ft, "v2.3_fulltext", regime)
    pr["input_mode"] = np.select([ft, pr.batch_num < ORIGINAL_FROM], ["fulltext", "scrubbed_digest"], "original_digest")
    pr["has_notice_period_dispute"] = ft | (pr.batch_num >= NOTICE_PERIOD_FROM).fillna(False).astype(bool)
    pr["has_signal_emails"] = ft | (pr.batch_num >= SIGNAL_EMAILS_FROM).fillna(False).astype(bool)

    def manifest_ids(folder: str) -> set:
        f = out / folder / "manifest.json"
        return {int(t) for t in json.loads(f.read_text(encoding="utf-8"))["threads"]} if f.exists() else set()
    early = ~ft & (pr.batch_num <= RECHECK_UPTO).fillna(False).astype(bool)
    pr["reduce_reason_rechecked"] = early & idx.isin(list(manifest_ids("reasons")))
    pr["praise_target_rechecked"] = early & idx.isin(list(manifest_ids("praise")))
    pr["digest_hid_messages"] = False
    pr["cp_checked"] = False
    pr["cp_complaint"] = pd.Series(pd.NA, index=idx, dtype="boolean")
    pr["cp_praise"] = pd.Series(pd.NA, index=idx, dtype="boolean")
    if (out / "fulltext").exists():
        import fulltext
        man = fulltext.manifest()
        g1 = {t for n, ths in man.items() if n.startswith("g") and n != "g00" for t in ths}
        pr["digest_hid_messages"] = idx.isin(list(g1))
        pr["cp_override"] = pd.Series(None, index=idx, dtype=object)
        ov = fulltext.cp_overrides()
        for th, r in cp_verdicts().items():
            if th in idx:
                pr.loc[th, ["cp_checked", "cp_complaint", "cp_praise"]] = [True, bool(r.get("complaint")), bool(r.get("praise"))]
                if th in ov:
                    pr.loc[th, "cp_override"] = ov[th].get("reason")
        pr["cp_checked"] = pr.cp_checked.astype(bool)
    return pr


def freeze(args) -> None:
    """Snapshot labels.parquet as a named training-label version (<datasets>/<name>.parquet) with a JSON
    manifest of counts per regime. Never overwrites a snapshot unless --force."""
    import datetime as dt
    import hashlib
    import subprocess
    src = args.out / "labels.parquet"
    l = pd.read_parquet(src)
    if "brief_version" not in l:
        sys.exit("labels.parquet has no provenance columns: run `merge` first")
    dest_dir = args.datasets or args.out.parent / "datasets"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{args.name}.parquet"
    if dest.exists() and not args.force:
        sys.exit(f"{dest} exists; pass --force to replace it")
    l.to_parquet(dest)
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                cwd=Path(__file__).parent).stdout.strip()
    except OSError:
        commit = None
    has = lambda s: l.signals.map(lambda x: x is not None and s in list(x))  # noqa: E731
    g1 = l[l.digest_hid_messages]
    by = lambda c: {str(k): int(v) for k, v in l[c].value_counts(dropna=False).sort_index().items()}  # noqa: E731
    ranges = {str(k): [g.batch.min(), g.batch.max()] for k, g in l[l.batch.notna()].groupby("brief_version")}
    man = {
        "name": args.name, "created": dt.datetime.now().isoformat(timespec="seconds"), "source": str(src),
        "code_commit": commit, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
        "threads": len(l), "columns": list(l.columns),
        "brief_version": by("brief_version"), "batch_ranges": ranges, "input_mode": by("input_mode"),
        "label_source": by("label_source"), "client_status": by("client_status"),
        "schema_version": by("schema_version") if "schema_version" in l else {"v2": len(l)},
        "has_notice_period_dispute": int(l.has_notice_period_dispute.sum()),
        "has_signal_emails": int(l.has_signal_emails.sum()),
        "reduce_reason_rechecked": int(l.reduce_reason_rechecked.sum()),
        "praise_target_rechecked": int(l.praise_target_rechecked.sum()),
        "group1": {"threads": len(g1), "relabelled": int(g1.label_source.eq("fulltext_relabel").sum()),
                   "still_on_digest": int(g1.label_source.ne("fulltext_relabel").sum())},
        "cp": {"checked": int(l.cp_checked.sum()),
               "complaint_label_vs_cp": {"both": int((has("complaint") & l.cp_complaint.eq(True)).sum()),
                                         "label_only": int((has("complaint") & l.cp_complaint.eq(False)).sum()),
                                         "cp_only": int((~has("complaint") & l.cp_complaint.eq(True)).sum())},
               "praise_label_vs_cp": {"both": int((has("praise") & l.cp_praise.eq(True)).sum()),
                                      "label_only": int((has("praise") & l.cp_praise.eq(False)).sum()),
                                      "cp_only": int((~has("praise") & l.cp_praise.eq(True)).sum())}},
        "signals": {str(k): int(v) for k, v in l.signals.explode().dropna().value_counts().items()},
        "note": args.note,
    }
    (dest_dir / f"{args.name}.manifest.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    print(json.dumps({k: man[k] for k in ("threads", "brief_version", "input_mode", "label_source", "group1", "cp")}, indent=1))
    print(f"-> {dest}")


def merge(args) -> None:
    out = args.out
    s = pd.read_parquet(out / "sample.parquet").set_index("thread_id")
    got, bad = read_labels(out / "out")
    # group1 full-text relabels (fulltext.py g001-g211, threads whose digest hid messages) replace the
    # main-run record for that thread when their batch passes fulltext's check; from g091 they are brief v3
    # (v3_row). short_two_way batches (s01..) are the first label of threads the main run never had.
    source = {th: "main_run" for th in got}
    if (out / "fulltext").exists():
        import fulltext
        for name in sorted(n for n in fulltext.manifest() if n[0] in "gs" and n != "g00"):
            if (out / "fulltext" / "out" / f"{name}.jsonl").exists() and fulltext.check_batch(name)[0] == "done":
                for r in fulltext.read_out(name):
                    th = r["th"]
                    if name.startswith("g") and th not in got:
                        continue
                    got[th] = v3_row(r, got.get(th)) if fulltext.is_v3(name) else r
                    source[th] = "fulltext_relabel" if name.startswith("g") else "fulltext_label"
        print("label_source:", pd.Series(source).value_counts().to_dict())
        apply_cp(out, got, source)
    missing = sorted(set(s.index) - set(got))
    print(f"valid {len(got)} / {len(s)}; invalid {len(bad)}; missing {len(missing)}")
    for b in bad[:10]:
        print("  ", b)
    lab = pd.DataFrame(got.values()).set_index("th")
    j = s.join(lab, rsuffix="_llm", how="inner")
    j = j.rename(columns={"topic_llm": "llm_topic"}) if "topic_llm" in j else j
    j["rule_topic"] = s.topic.reindex(j.index)
    j["llm_topic"] = lab.topic.reindex(j.index)
    j["churn_risk"] = [churn_risk(a, b, c, d) for a, b, c, d in
                       zip(j.signals, j.client_sentiment, j.get("subtopic", pd.Series(None, index=j.index)), j.stage)]
    people = out / "scrubbed" / "people.parquet"
    if "staff_involved" in j:
        # scrubbed waves: placeholders back to real addresses and CSIDs via people.parquet (local only).
        # original-text waves: emails as given; emails and full names matched to StaffCentral for the CSID
        pp = pd.read_parquet(people).groupby("placeholder").key.agg(list) if people.exists() else pd.Series(dtype=object)
        from scrub import load_roster
        ros = load_roster(cache=out.parent / "pipeline" / "staff_roster.parquet")
        by_mail = {}
        for c in ("company_email", "customer_email"):
            for e, i in zip(ros[c].str.lower(), ros.csid):
                if isinstance(e, str):
                    by_mail.setdefault(e, set()).add(i)
        full = (ros["first"].fillna("") + " " + ros["last"].fillna("")).str.lower().str.split().str.join(" ")
        by_name = full.to_frame("n").assign(csid=ros.csid).groupby("n").csid.agg(set).to_dict()

        # per-client name index: a first name, nickname or username ("Gelo", "GeloP") is only resolved when it is
        # unique among the staff StaffCentral lists for the thread's client
        def toks(r):
            t = {str(r.username).lower()} if isinstance(r.username, str) else set()
            for c in ("first", "last"):
                if isinstance(getattr(r, c), str):
                    t |= set(getattr(r, c).lower().split())
            if isinstance(r.first, str) and isinstance(r.last, str):
                t.add(" ".join(f"{r.first} {r.last}".lower().split()))
            return t
        per_client: dict[str, dict[str, set]] = {}
        for r in ros.dropna(subset=["client"]).itertuples():
            for sc in re.split(r"[,;/\s]+", str(r.client)):
                for t in toks(r):
                    per_client.setdefault(sc.upper(), {}).setdefault(t, set()).add(r.csid)

        def keys_of(x, client):
            if PLACEHOLDER.fullmatch(x):
                return pp.get(x, [])
            x = " ".join(x.strip().lower().split())
            if "@" in x:
                return [x] + [f"csid:{i}" for i in by_mail.get(x, ())] if len(by_mail.get(x, ())) <= 1 else [x]
            hit = by_name.get(x, set())
            if len(hit) != 1:
                idx = per_client.get(str(client).upper(), {})
                hit = idx.get(x, set())
                if not hit and " " in x:      # "Ana Grace": every word must belong to the same person
                    hit = set.intersection(*(idx.get(w, set()) for w in x.split()))
            return [f"csid:{next(iter(hit))}"] if len(hit) == 1 else []     # only a unique match

        def resolve(phs, want, client=None):
            keys = [k for ph in (phs if isinstance(phs, (list, np.ndarray)) else []) for k in keys_of(str(ph), client)]
            keys = list(dict.fromkeys(keys))
            return [k[5:] for k in keys if k.startswith("csid:")] if want == "csid" else [k for k in keys if "@" in k]
        j["staff_involved_emails"] = [resolve(x, "email", c) for x, c in zip(j.staff_involved, j.client)]
        j["staff_involved_csid"] = [resolve(x, "csid", c) for x, c in zip(j.staff_involved, j.client)]
        n = j.staff_involved.map(lambda x: len(x) if isinstance(x, (list, np.ndarray)) else 0)
        print(f"staff_involved: {(n > 0).mean():.0%} of threads name a staff member; "
              f"{(j.staff_involved_emails.map(len) > 0).sum()} resolve to an email, {(j.staff_involved_csid.map(len) > 0).sum()} to a CSID")
    # who is praised: the agents' praise_target (from b339, and the b000-b338 re-check), else derived:
    # a praise thread naming a staff member -> staff, otherwise cloudstaff (rough: misses "both")
    has_praise = j.signals.map(lambda s: s is not None and "praise" in list(s))
    named = j.staff_involved.map(lambda x: isinstance(x, (list, np.ndarray)) and len(x) > 0) \
        if "staff_involved" in j else pd.Series(False, index=j.index)
    llm_pt = j["praise_target"] if "praise_target" in j else pd.Series(None, index=j.index, dtype=object)
    derived = np.where(named, "staff", "cloudstaff")
    j["praise_target"] = np.where(~has_praise, None, np.where(llm_pt.notna(), llm_pt, derived))
    j["praise_target_source"] = np.where(~has_praise, None, np.where(llm_pt.notna(), "llm", "derived"))
    print("praise_target:", j.praise_target.value_counts().to_dict(), "| source:", j.praise_target_source.value_counts().to_dict())
    has_praise = j.signals.map(lambda s: s is not None and "praise" in list(s))
    bad_pt = has_praise != j.praise_target.notna()
    if bad_pt.any():      # (praise in signals) == (praise_target is not None), after cp overlay and re-checks
        sys.exit(f"praise_target out of step with praise on {bad_pt.sum()} threads: {list(j.index[bad_pt][:10])}")
    j["label_source"] = pd.Series(source).reindex(j.index).fillna("main_run")
    if (out / "original").exists():      # the full run: record which labelling regime each row came from
        prov = provenance(out, j.label_source)
        j = j.drop(columns=[c for c in prov if c in j]).join(prov)
        if "schema_version" in j:
            j.loc[j.schema_version.eq("v3.0"), "brief_version"] = "v3.0_fulltext"
        print("brief_version:", j.brief_version.value_counts().sort_index().to_dict())
    j["client_status"] = client_status(j)
    print("client_status:", j.client_status.value_counts().to_dict())
    j.reset_index().to_parquet(out / "labels.parquet")
    pd.set_option("display.width", 250)
    wt = j.weight
    agree = (j.rule_topic == j.llm_topic) | (j.rule_topic == j.topic_2)
    print(f"\nrule topic = LLM main topic: {(j.rule_topic == j.llm_topic).mean():.1%}  "
          f"(main or second: {agree.mean():.1%}); weighted to all useful threads: {(agree * wt).sum() / wt.sum():.1%}")
    print("\nper rule topic: share where the LLM agrees (main or second), n")
    print(j.assign(a=agree).groupby("rule_topic").a.agg(["mean", "size"]).round(2).sort_values("size", ascending=False).to_string())
    print("\nwhat the rule 'other' threads really are (LLM main topic):")
    print(j[j.rule_topic == "other"].llm_topic.value_counts().to_string())
    print("\nLLM suggested topics (when it said other):", j.suggested_topic.dropna().value_counts().head(25).to_dict())
    print("\nnature:", j.nature.value_counts().to_dict())
    print("stage:", j.stage.value_counts().to_dict())
    print("outcome:", j.outcome.value_counts().to_dict())
    print("sentiment:", j.client_sentiment.value_counts().to_dict())
    sig = j.signals.explode().dropna()
    print("signals (threads):", sig.value_counts().to_dict())
    print("\nweighted to all useful threads:")
    for col in ("nature", "outcome", "client_sentiment"):
        print(" ", col, (j.groupby(col).weight.sum() / wt.sum()).round(3).sort_values(ascending=False).to_dict())


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--n", type=int, default=400)
    p.add_argument("--batches", type=int, default=8)
    p.add_argument("--brief", choices=["v1", "v2"], default="v2")
    p.add_argument("--reuse", type=Path, help="sample.parquet of an earlier sample: label the same threads")
    p.add_argument("--ids", type=Path, help="with --reuse: text file of thread ids to keep")
    p.add_argument("--all", action="store_true", help="full run: every worthwhile thread, shuffled")
    p.add_argument("--batch-size", type=int, default=45, help="with --all: threads per batch")
    p.add_argument("--append", action="store_true", help="with --all: add only threads not yet in the run")
    p.add_argument("--short-two-way", action="store_true",
                   help="with --all: also the 2-message two-way threads (catalog short_two_way, from 2026-12-15)")
    p = sub.add_parser("merge")
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("compare")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--other", default="out_haiku", help="folder (inside --out) with the second model's labels")
    p.add_argument("--ref", default="out", help="folder (inside --out) with the reference labels")
    p = sub.add_parser("freeze", help="snapshot labels.parquet as a named training-label version")
    p.add_argument("--out", type=Path, required=True, help="the full_run folder")
    p.add_argument("--name", default="labels_v1")
    p.add_argument("--datasets", type=Path, help="default: <full_run>/../datasets")
    p.add_argument("--note", default="")
    p.add_argument("--force", action="store_true")
    args = ap.parse_args()
    {"prep": prep, "merge": merge, "compare": compare, "freeze": freeze}[args.cmd](args)


if __name__ == "__main__":
    main()
