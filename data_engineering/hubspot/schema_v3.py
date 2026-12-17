"""Label schema v3 for HubSpot email threads: one definition that validates labels, drives constrained JSON
decoding for a local LLM (vLLM guided_json), writes the brief, and maps the v2 labels across.

Locked by the user 2026-12-15 (PLAN.md §3, "10 Locked Taxonomy Rules"), plus the
polite-thanks rule from the cp praise spot-check (FULL_RUN.md 2026-12-15).

Who owns what:
    Tier 1 (classifier, every thread): topic, topic_2, subtopic, nature, client_sentiment
                                       (+ signal probabilities and the any_client_friction screen, not in a record)
    Tier 2 (LLM, flagged threads):     signals, signal_emails, complaint_target, complaint_severity,
                                       praise_target, reduce_reason, summary, confidence
    Not asked of any model any more:   outcome (internal systems), stage (topic + client_context),
                                       staff_involved (staff_mentions.py), evidence (= first signal_emails quote)

    from schema_v3 import Tier1Labels, Tier2Labels, FullLabels, validate_record, json_schema, brief_v3, from_v2
    FullLabels.model_validate(d, context={"parties": {0: "client", 1: "cloudstaff", ...}})   # speaker rule
    python schema_v3.py schema --kind tier2 > tier2.schema.json
    python schema_v3.py brief --mode full > brief_v3.md
    python schema_v3.py check-v2 --labels <labels_v1.parquet>     # how the v2 labels map across
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

SCHEMA_VERSION = "v3.0"

# ------------------------------------------------------------------------------------------------- topics
TOPICS = {
    "recruitment": "finding / interviewing / selecting candidates for the client, job requests (a concrete JR or "
                   "candidate search is open)",
    "onboarding_it": "new starter setup, start dates, equipment, IT access, systems, portal reports",
    "attendance_leave": "absences, leave, lateness, schedules, overtime, outages at the staff member's home",
    "staff_performance": "quality of work, coaching, incident reports, reviews of the staff member",
    "compensation_rewards": "staff salary, bonus, pay rise, incentives, budget approvals for staff pay",
    "billing": "invoices, payments, remittances, credits, rates, price changes, suspension for non-payment",
    "contract_sow": "contracts, schedules of work, agreements, renewals, terms",
    "offboarding_disengagement": "staff leaving: resignation, termination, buyout, dismissal by Cloudstaff",
    "account_management": "relationship check-ins, a new contact, meetings, feedback, NPS, visits and events",
    "training_development": "training, courses, upskilling of staff",
    "staff_work_output": "the staff member's own day-to-day work (reports, tasks for the client's business)",
    "sales_prospecting": "selling Cloudstaff: prospects, proposals, pricing, referrals, expansion before a JR exists",
    "hr_staff_welfare": "staff wellbeing, benefits, HR matters, IDs, events, workspace and team setup",
    "other": "none of the above",
}
TopicT = Literal[tuple(TOPICS)]  # type: ignore[valid-type]

# Rule 10 additions are marked NEW; merged v2 subtopics are listed in SUBTOPIC_MAP_V2 below.
SUBTOPICS: dict[str, dict[str, str]] = {
    "recruitment": {
        "role_request": "a role is requested or briefed (new or replacement: replacement_staff says which)",
        "candidates_and_interviews": "shortlists, CVs, interviews, tests, feedback on candidates",
        "offer_and_start_date": "offer, acceptance, SOW for the hire, start date",
        "role_on_hold_or_cancelled": "the client pauses or cancels an open role",
    },
    "onboarding_it": {
        "start_setup": "first-day setup, accounts and onboarding steps for a new starter",
        "equipment_or_it_issue": "laptops, headsets, monitors, internet; a device or system failing",
        "system_access": "logins, VPN, permissions, software installs, security tools",
        "reports_and_notifications": "NEW: automated portal / leave-report subscriptions and notification bugs",
    },
    "attendance_leave": {
        "leave_request": "planned leave asked for or approved",
        "unplanned_absence": "sick days, no-shows, power or internet outages at home",
        "schedule_or_lateness": "shift times, lateness, schedule changes, overtime",
        "holidays": "public holidays and holiday schedules",
    },
    "staff_performance": {
        "review_or_coaching": "reviews, coaching, feedback on a staff member (good or bad)",
        "concern_or_incident": "a quality concern, incident, misconduct, NTE or warning",
    },
    "compensation_rewards": {
        "pay_rise": "salary increase or review",
        "bonus_or_incentive": "bonuses, incentives, commission, gifts paid as pay",
        "salary_or_payroll_query": "a question about pay, payroll or deductions",
    },
    "billing": {
        "invoice_query_or_dispute": "a question about, or a dispute of, an invoice or charge",
        "credit_or_refund": "credit notes, refunds, adjustments",
        "overdue_or_suspension": "overdue invoices, failed payments, suspension notices",
        "invoice_contacts_or_setup": "billing contacts, invoice delivery, payment method setup",
        "price_change": "a Cloudstaff rate or fee change",
        "payment_or_remittance": "NEW: pre-due reminders, wire / remittance confirmations",
    },
    "contract_sow": {
        "new_contract_or_sow": "a new agreement or SOW",
        "amendment_or_terms": "changes to terms, renewals, notice and termination terms",
    },
    "offboarding_disengagement": {
        "staff_resignation": "a staff member resigns (and what happens next)",
        "client_ends_staff": "the client ends a staff member, cuts headcount or ends the contract",
        "staff_buyout": "NEW: the client asks about or arranges buying out staff to employ them directly",
        "cloudstaff_dismissal": "NEW: Cloudstaff dismisses a staff member (e.g. misconduct, fraud, AWOL)",
    },
    "account_management": {
        "check_in_or_review": "check-ins, account reviews, feedback, NPS, account planning",
        "new_contact": "a new point of contact on either side is introduced",
        "meeting_scheduling": "arranging a meeting or call",
        "client_visits_and_sponsorship": "NEW: site / office visits, travel, events and sponsorships",
    },
    "training_development": {"training": "training requests, courses and progress"},
    "staff_work_output": {"work_output": "the staff member's tasks, reports, queries and handovers"},
    "sales_prospecting": {
        "new_prospect": "cold or first contact with a company that is not yet a client (incl. an independent "
                        "branch that shares a client's domain)",
        "pricing_or_proposal": "pricing, quotes, proposals for roles",
        "expansion_discussion": "an existing client explores more roles before any concrete JR is opened",
        "client_referral": "NEW: an existing client or partner introduces an outside referral",
    },
    "hr_staff_welfare": {
        "events_or_engagement": "staff events, celebrations, engagement activities",
        "benefits_and_wellbeing": "benefits, HMO, wellbeing",
        "documents_and_ids": "government IDs, certificates, HR documents",
        "workspace_and_setup": "NEW: WFH / WFO, office seats, internal transfers between teams, team perks",
    },
    "other": {},
}
for _t in SUBTOPICS.values():
    _t.setdefault("other", "none of the subtopics above")
NEW_SUBTOPICS = {(t, s) for t, subs in SUBTOPICS.items() for s, h in subs.items() if h.startswith("NEW:")}

# v2 (topic, subtopic) -> v3 subtopic. Merged: under ~50 threads in 2026, or a near-copy of a signal.
SUBTOPIC_MAP_V2 = {
    ("recruitment", "new_role_request"): "role_request",
    ("recruitment", "replacement_hire"): "role_request",            # replacement_staff carries it (98%)
    ("recruitment", "candidates_and_interviews"): "candidates_and_interviews",
    ("recruitment", "offer_and_start_date"): "offer_and_start_date",
    ("recruitment", "role_on_hold_or_cancelled"): "role_on_hold_or_cancelled",
    ("onboarding_it", "start_setup"): "start_setup",
    ("onboarding_it", "equipment"): "equipment_or_it_issue",
    ("onboarding_it", "it_issue_or_outage"): "equipment_or_it_issue",
    ("onboarding_it", "system_access"): "system_access",
    ("attendance_leave", "leave_request"): "leave_request",
    ("attendance_leave", "absence_or_sick"): "unplanned_absence",
    ("attendance_leave", "power_or_internet_outage"): "unplanned_absence",
    ("attendance_leave", "lateness_or_schedule"): "schedule_or_lateness",
    ("attendance_leave", "overtime"): "schedule_or_lateness",
    ("attendance_leave", "holidays"): "holidays",
    ("staff_performance", "coaching_or_review"): "review_or_coaching",
    ("staff_performance", "praise"): "review_or_coaching",          # the praise signal carries it (97%)
    ("staff_performance", "quality_concern"): "concern_or_incident",
    ("staff_performance", "incident_or_misconduct"): "concern_or_incident",
    ("compensation_rewards", "pay_rise"): "pay_rise",
    ("compensation_rewards", "bonus_or_incentive"): "bonus_or_incentive",
    ("compensation_rewards", "salary_or_payroll_query"): "salary_or_payroll_query",
    ("billing", "invoice_query"): "invoice_query_or_dispute",
    ("billing", "disputed_charge"): "invoice_query_or_dispute",     # complaint / price pushback carry it (93%)
    ("billing", "credit_or_refund"): "credit_or_refund",
    ("billing", "late_or_missed_payment"): "overdue_or_suspension",  # payment_problem (94%)
    ("billing", "suspension_notice"): "overdue_or_suspension",       # payment_problem (99%)
    ("billing", "invoice_contacts_or_setup"): "invoice_contacts_or_setup",
    ("billing", "price_change"): "price_change",
    ("contract_sow", "new_contract_or_sow"): "new_contract_or_sow",
    ("contract_sow", "amendment_or_terms"): "amendment_or_terms",
    ("contract_sow", "renewal"): "amendment_or_terms",               # 21 threads
    ("contract_sow", "notice_or_termination_terms"): "amendment_or_terms",  # 26 threads
    ("offboarding_disengagement", "staff_resignation"): "staff_resignation",
    ("offboarding_disengagement", "replacement_of_leaver"): "staff_resignation",  # replacement_staff (97%)
    ("offboarding_disengagement", "client_ends_staff"): "client_ends_staff",
    ("offboarding_disengagement", "reduce_headcount"): "client_ends_staff",       # reduce_staff (99%)
    ("offboarding_disengagement", "contract_ending"): "client_ends_staff",        # reduce_staff (97%)
    ("account_management", "check_in_or_review"): "check_in_or_review",
    ("account_management", "feedback_or_nps"): "check_in_or_review",
    ("account_management", "account_planning"): "check_in_or_review",
    ("account_management", "new_contact"): "new_contact",
    ("account_management", "meeting_scheduling"): "meeting_scheduling",
    ("training_development", "training_request"): "training",
    ("training_development", "training_progress"): "training",
    ("staff_work_output", "task_or_report"): "work_output",
    ("staff_work_output", "work_query"): "work_output",
    ("staff_work_output", "handover"): "work_output",
    ("sales_prospecting", "new_prospect"): "new_prospect",
    ("sales_prospecting", "proposal_or_quote"): "pricing_or_proposal",
    ("sales_prospecting", "new_role_pricing"): "pricing_or_proposal",
    ("sales_prospecting", "expansion_discussion"): "expansion_discussion",
    ("hr_staff_welfare", "events_or_engagement"): "events_or_engagement",
    ("hr_staff_welfare", "benefits"): "benefits_and_wellbeing",
    ("hr_staff_welfare", "wellbeing"): "benefits_and_wellbeing",
    ("hr_staff_welfare", "documents_and_ids"): "documents_and_ids",
    ("hr_staff_welfare", "staff_query"): "other",                    # 32 threads
}

# ------------------------------------------------------------------------------------------------ signals
SIGNALS = {
    # client-stance: client-voiced only (rule 1)
    "complaint": "the client says it is dissatisfied with Cloudstaff, its service, a staff member, billing or a "
                 "process. Co-fires with the issue signals (staff_performance_issue, staff_attendance_issue, "
                 "price_or_cost_pushback, payment_problem, notice_period_dispute) whenever the client voices "
                 "dissatisfaction about that issue",
    "praise": "the client evaluates Cloudstaff or a placed staff member positively (quality, character, value, "
              "results). NOT courtesy thanks for a reply or an action",
    "price_or_cost_pushback": "the client resists Cloudstaff fees, rates, pay-rise costs or billed charges",
    "churn_threat": "the client signals the whole account or vendor relationship is at risk, or freezes hiring "
                    "with Cloudstaff",
    "competitor_or_insourcing": "an existing client's seats, spend or relationship move or may move to another "
                                "provider, in-house, onshore or a direct hire",
    "notice_period_dispute": "the client disputes the notice period or its charges",
    "urgent_request": "the client marks something urgent / ASAP / today",
    # event signals: may come from a Cloudstaff / AR / HR recap of a real event (rule 1)
    "add_staff": "an existing (or returning former) client confirms MORE headcount than it has now",
    "replacement_staff": "someone is hired or arranged to replace a staff member who left or is leaving",
    "reduce_staff": "headcount goes DOWN: the client ends, cuts or will not replace staff, or ends the contract",
    "payment_problem": "an invoice is overdue, a payment failed or bounced, or suspension for non-payment",
    # issue signals: either side may report the event; complaint is the client's dissatisfaction about it
    "staff_performance_issue": "a concern about a staff member's work quality or conduct",
    "staff_attendance_issue": "the CLIENT is concerned about absence, lateness, unplanned leave or outages",
    "escalation_to_management": "a conflict or unresolved issue is taken to senior management / directors",
    # staff-voiced only
    "staff_concern": "a placed staff member raises their own problem or a concern on the client's behalf",
}
SignalT = Literal[tuple(SIGNALS)]  # type: ignore[valid-type]
CLIENT_STANCE = {"complaint", "praise", "price_or_cost_pushback", "churn_threat", "competitor_or_insourcing",
                 "notice_period_dispute", "urgent_request"}
EVENT_SIGNALS = {"payment_problem", "reduce_staff", "replacement_staff", "add_staff"}
STAFF_VOICED = {"staff_concern"}
# Tier 1 screen (user decision 2026-12-15): v2 `complaint` alone caught 62% of hand-confirmed complaint emails,
# 91% with these issue signals, so the Tier 1 high-recall target is their union.
FRICTION_SIGNALS = ["complaint", "staff_performance_issue", "staff_attendance_issue", "price_or_cost_pushback",
                    "payment_problem", "notice_period_dispute", "churn_threat", "competitor_or_insourcing",
                    "escalation_to_management"]
V3_ONLY_SIGNALS = {"churn_threat"}

# parties as signals.py / the digests name them
CLOUDSTAFF_PARTIES = {"cloudstaff", "system"}
STAFF_PARTIES = {"cs_staff", "cs_staff?"}
NOT_CLIENT_VOICE = CLOUDSTAFF_PARTIES | STAFF_PARTIES

# ---------------------------------------------------------------------------------- per-signal detail fields
COMPLAINT_TARGETS = ["staff", "cloudstaff", "both"]
COMPLAINT_SEVERITY = {
    "routine_friction": "ordinary dissatisfaction raised and handled in the normal course, including one or two "
                        "follow-ups that get answered, frustrated wording on its own, an issue fixed within the "
                        "thread after normal back-and-forth, a past problem mentioned in passing, a polite inquiry "
                        "about a credit or proration, a prospect negotiating terms, or urgency on its own",
    "severe_escalation": "the client does at least ONE of: (1) takes the issue to, or says it will take it to, "
                         "Cloudstaff management or directors; (2) demands a refund, credit, discount or waived "
                         "charge as compensation for a failure or disputed charge (not a polite inquiry about a "
                         "routine credit or proration); (3) threatens the account, the contract or future hiring; "
                         "(4) chases the same issue at least TWICE after first raising it with no real answer from "
                         "Cloudstaff in between (three or more client messages on it), or says it has been chasing "
                         "for weeks or months",
}
PRAISE_TARGETS = ["staff", "cloudstaff", "both"]
# rule 5: the order is the tie-breaker when several reasons are given (first listed wins)
REDUCE_REASONS = {
    "service_or_billing_dissatisfaction": "unhappy with Cloudstaff itself (service, support, invoices, charges, "
                                          "contract terms such as the notice period), not the staff member's work",
    "moving_to_competitor_or_inhouse": "the work goes to another provider, in-house, onshore, or a direct hire",
    "remote_or_model_fit": "the remote / offshore model is not a fit for the role or the client",
    "staff_performance": "unhappy with that staff member's work, conduct or attendance",
    "cost_or_budget": "cost, budget or cash flow",
    "client_business_change": "the client's own business changes: lost work, sold, closing, less demand",
    "restructure": "the client reorganises its team or roles",
    "work_ended": "the project or piece of work is finished, or the role was only temporary",
    "resigned_not_replaced": "a staff member resigned and the client will not replace them, no other reason",
    "not_stated": "no reason given (a bare \"business reasons\" counts as not stated)",
    "other": "a reason that fits none of the above",
}
NATURE = {
    "client_conversation": "the client and Cloudstaff (or its staff) talk to each other",
    "mostly_internal_cloudstaff": "mostly Cloudstaff people talking among themselves; the client barely appears",
    "staff_member_writing": "mostly the placed staff member writing (often from a client address)",
    "vendor_or_third_party": "a vendor, partner or other third party, not the client",
    "automated_or_notifications": "automated messages and notifications",
    "mixed": "an automated opener followed by a human reply, OR the client plus internal Cloudstaff / staff "
             "multi-party chatter",
}
SENTIMENT = ["positive", "neutral", "negative", "mixed"]


# ------------------------------------------------------------------------------------------------ models
class SignalQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int = Field(ge=0, description="the message's n in the thread")
    quote: str = Field(min_length=1, max_length=300, description="max 15 words, verbatim from that message")


class Tier1Labels(BaseModel):
    """Classifier-owned labels (every thread)."""
    model_config = ConfigDict(extra="forbid")
    th: int
    topic: TopicT  # type: ignore[valid-type]
    subtopic: str
    topic_2: Optional[TopicT] = None  # type: ignore[valid-type]
    nature: Literal[tuple(NATURE)]  # type: ignore[valid-type]
    client_sentiment: Literal[tuple(SENTIMENT)]  # type: ignore[valid-type]

    @model_validator(mode="after")
    def _topics(self):
        if self.topic_2 is not None and self.topic_2 == self.topic:
            raise ValueError("topic_2 must differ from topic (or be null)")
        if self.subtopic not in SUBTOPICS[self.topic]:
            raise ValueError(f"subtopic {self.subtopic!r} is not a subtopic of {self.topic}")
        return self


class Tier2Labels(BaseModel):
    """LLM-owned labels (threads the Tier 1 screen flags, or low-confidence ones)."""
    model_config = ConfigDict(extra="forbid")
    th: int
    signals: list[SignalT] = Field(default_factory=list)  # type: ignore[valid-type]
    signal_emails: dict[SignalT, list[SignalQuote]] = Field(default_factory=dict)  # type: ignore[valid-type]
    complaint_target: Optional[Literal[tuple(COMPLAINT_TARGETS)]] = None  # type: ignore[valid-type]
    complaint_severity: Optional[Literal[tuple(COMPLAINT_SEVERITY)]] = None  # type: ignore[valid-type]
    praise_target: Optional[Literal[tuple(PRAISE_TARGETS)]] = None  # type: ignore[valid-type]
    reduce_reason: Optional[Literal[tuple(REDUCE_REASONS)]] = None  # type: ignore[valid-type]
    summary: str = Field(max_length=300)
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _signals(self, info: ValidationInfo):
        s = list(self.signals)
        if len(set(s)) != len(s):
            raise ValueError("signals repeat")
        if set(self.signal_emails) != set(s) or any(not v for v in self.signal_emails.values()):
            raise ValueError("signal_emails needs exactly one non-empty list per signal")
        for field, sig in (("complaint_target", "complaint"), ("complaint_severity", "complaint"),
                           ("praise_target", "praise"), ("reduce_reason", "reduce_staff")):
            if (sig in s) != (getattr(self, field) is not None):
                raise ValueError(f"{field} is set exactly when {sig} is in signals")
        if len(self.summary.split()) > 25:
            raise ValueError("summary is longer than 25 words")
        parties = (info.context or {}).get("parties") if info else None
        if parties:
            check_speakers(self.signal_emails, parties)
        return self


def check_speakers(signal_emails: dict, parties: dict) -> None:
    """Rule 1: client-stance quotes come from client-side messages (never Cloudstaff or placed staff);
    staff_concern from placed staff. parties: {n: party} for the thread (party names as in signals.py,
    with "cs_staff?" for a client-address sender who is probably staff)."""
    for sig, items in signal_emails.items():
        for x in items:
            n = x.n if isinstance(x, SignalQuote) else x["n"]
            p = parties.get(n) or parties.get(str(n))
            if p is None:
                raise ValueError(f"{sig}: message n={n} is not in the thread")
            if sig in CLIENT_STANCE and p in NOT_CLIENT_VOICE:
                raise ValueError(f"{sig} must be client-voiced; n={n} is {p}")
            if sig in STAFF_VOICED and p not in STAFF_PARTIES:
                raise ValueError(f"{sig} must be voiced by placed staff; n={n} is {p}")


class FullLabels(Tier1Labels, Tier2Labels):
    """Every v3 field: for a full LLM pass (benchmarks, QA audits) and for hand validation."""
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _nature(self):
        if self.nature == "mostly_internal_cloudstaff" and CLIENT_STANCE & set(self.signals):
            raise ValueError("mostly_internal_cloudstaff cannot carry client-stance signals (rule 9)")
        return self


MODELS = {"tier1": Tier1Labels, "tier2": Tier2Labels, "full": FullLabels}


def validate_record(d: dict, kind: str = "full", parties: dict | None = None) -> list[str]:
    """Schema errors of one record ([] if valid)."""
    from pydantic import ValidationError
    try:
        MODELS[kind].model_validate(d, context={"parties": parties} if parties else None)
        return []
    except ValidationError as e:
        return [f"{'.'.join(map(str, x['loc'])) or 'record'}: {x['msg']}" for x in e.errors()]


def json_schema(kind: str = "tier2") -> dict:
    """JSON schema for constrained decoding. Cross-field rules (subtopic belongs to topic, detail fields set
    exactly when their signal is) are not expressible here; run validate_record on every output."""
    s = MODELS[kind].model_json_schema()
    if kind in ("tier1", "full"):
        s["properties"]["subtopic"]["enum"] = sorted({x for subs in SUBTOPICS.values() for x in subs})
    return s


# ------------------------------------------------------------------------------------- derived from labels
def any_client_friction(signals) -> bool:
    return bool(set(list(signals) if signals is not None else []) & set(FRICTION_SIGNALS))


def churn_risk_v3(signals, sentiment: str | None = None, complaint_severity: str | None = None,
                  reduce_reason: str | None = None, client_status: str | None = None) -> str:
    """Rule-based alert level until the churn model replaces it.
    high   = churn_threat; competitor_or_insourcing; reduce_staff for any reason but work_ended
    medium = reduce_staff because the work ended; a severe complaint; a notice-period dispute; a complaint or
             price pushback with negative / mixed tone or an escalation; a payment problem with negative tone
    low    = any other warning sign (complaint, escalation, price pushback, payment problem, staff issue,
             negative tone)
    Not an existing client (client_context.client_status_pit): competitor and churn signals are ignored."""
    s = set(list(signals) if signals is not None else [])
    if client_status is not None and client_status not in ("existing_client", "boomerang_inactive"):
        s -= {"competitor_or_insourcing", "churn_threat"}
    neg = sentiment in ("negative", "mixed")
    if {"churn_threat", "competitor_or_insourcing"} & s or ("reduce_staff" in s and reduce_reason != "work_ended"):
        return "high"
    if "reduce_staff" in s or complaint_severity == "severe_escalation" or "notice_period_dispute" in s \
            or ({"complaint", "price_or_cost_pushback"} & s and (neg or "escalation_to_management" in s)) \
            or ("payment_problem" in s and sentiment == "negative"):
        return "medium"
    if {"complaint", "escalation_to_management", "price_or_cost_pushback", "payment_problem",
            "staff_performance_issue", "staff_attendance_issue"} & s or sentiment == "negative":
        return "low"
    return "none"


def crm_header(status: str | None, seats=None, tenure_months=None, seats_change_90d=None,
               days_to_first_start=None) -> str:
    """The strictly causal record-based context line put at the top of every thread (client_context.py),
    so the model never guesses whether the company was a client without peeking at future starts."""
    def f(x, fmt="{:.0f}"):
        return "unknown" if x is None or x != x else fmt.format(x)
    parts = [f"CLIENT_STATUS={status or 'unknown'}", f"ACTIVE_SEATS={f(seats)}", f"TENURE_MONTHS={f(tenure_months)}",
             f"SEATS_CHANGE_90D={f(seats_change_90d, '{:+.0f}')}"]
    if status == "prospect_at_time" and days_to_first_start is not None and days_to_first_start == days_to_first_start:
        parts.append(f"FIRST_STAFF_START_IN_DAYS={f(days_to_first_start)}")
    return "[" + " | ".join(parts) + "]"


# --------------------------------------------------------------------------------------- v2 -> v3 mapper
def from_v2(r) -> dict:
    """A v2 label row (labels.parquet / labels_v1) in v3 terms, with what v2 never asked masked:
    churn_threat, complaint_target, complaint_severity, and the NEW subtopics (a v2 row can never be one).
    notice_period_dispute is masked by the row's own provenance (has_notice_period_dispute).
    A row labelled natively on brief v3 (schema_version == SCHEMA_VERSION: group1 from g091, short_two_way)
    passes through unchanged and unmasked."""
    g = r.get if isinstance(r, dict) else (lambda k, d=None: getattr(r, k, d))
    if g("schema_version") == SCHEMA_VERSION:
        sigs = [s for s in list(g("signals") if g("signals") is not None else []) if s in SIGNALS]
        t2 = g("topic_2")
        none = lambda x: None if x is None or x != x else x  # noqa: E731  (NaN from parquet -> None)
        return {
            "topic": g("llm_topic") or g("topic"), "subtopic": g("subtopic"), "topic_2": none(t2),
            "nature": g("nature"), "client_sentiment": g("client_sentiment"), "signals": sigs,
            "praise_target": none(g("praise_target")), "reduce_reason": none(g("reduce_reason")),
            "complaint_target": none(g("complaint_target")), "complaint_severity": none(g("complaint_severity")),
            "any_client_friction": any_client_friction(sigs),
            "mask_churn_threat": False, "mask_complaint_detail": False, "mask_notice_period_dispute": False,
        }
    topic = g("llm_topic") or g("topic")
    sub = SUBTOPIC_MAP_V2.get((topic, g("subtopic")), "other")
    t2 = g("topic_2")
    t2 = None if (t2 is None or t2 != t2 or t2 == topic) else t2
    sigs = [s for s in list(g("signals") if g("signals") is not None else []) if s in SIGNALS]
    rr = g("reduce_reason")
    return {
        "topic": topic, "subtopic": sub, "topic_2": t2, "nature": g("nature"), "client_sentiment": g("client_sentiment"),
        "signals": sigs, "praise_target": g("praise_target") if "praise" in sigs else None,
        "reduce_reason": (rr if rr in REDUCE_REASONS else "other") if "reduce_staff" in sigs else None,
        "complaint_target": None, "complaint_severity": None,
        "any_client_friction": any_client_friction(sigs),
        "mask_churn_threat": True, "mask_complaint_detail": True,
        "mask_notice_period_dispute": not bool(g("has_notice_period_dispute", True)),
    }


# ----------------------------------------------------------------------------------------------- brief
def _list(d: dict, indent: str = "    ") -> str:
    return "\n".join(f"{indent}- {k}: {v}" for k, v in d.items())


def brief_v3(mode: str = "full") -> str:
    """The v3 brief. mode "full": every field (benchmarks, QA audits, hand validation guide). mode "tier2":
    only the Tier 2 fields; the thread's Tier 1 topic is given in the input."""
    subs = "\n".join(f"  {t}:\n" + _list(s, "      ") for t, s in SUBTOPICS.items() if s)
    tier1 = f"""- "topic": the main subject, one of:
{_list(TOPICS, "    ")}
- "subtopic": one subtopic of that topic (or "other"):
{subs}
  Sales vs recruitment: use sales_prospecting / expansion_discussion only while an existing client explores more
  roles with no concrete job request yet; once a JR or candidate search is open, the topic is recruitment. An
  existing client or partner introducing an outside company is sales_prospecting / client_referral; a cold pitch
  to an independent branch that only shares a client's email domain is new_prospect.
- "topic_2": a second, DIFFERENT topic if the thread clearly covers two, else null (never the same as topic)
- "nature": one of:
{_list(NATURE, "    ")}
  A client contact who works in HR or as an intermediary and calls THEIR customer "the client" is still the
  client (client_conversation), not Cloudstaff talking internally. mostly_internal_cloudstaff can never carry a
  client-stance signal.
- "client_sentiment": the client's overall tone, one of {SENTIMENT}
"""
    tier2 = f"""- "signals": a list (may be empty). Mark only what the thread shows happened or was said, never what might.
  WHO MUST BE SPEAKING (check every quote you give):
    - client-stance signals ({", ".join(sorted(CLIENT_STANCE))}): only from the CLIENT's own messages, never
      from a Cloudstaff message and never from text pasted from a Cloudstaff email.
    - event signals ({", ".join(sorted(EVENT_SIGNALS))}): also from a Cloudstaff, AR or HR message that recaps or
      confirms an event that really happened. Not from speculation, background remarks, or a Cloudstaff offer
      the client does not take up.
    - staff_concern: only from a placed staff member ("Cloudstaff staff" / "Cloudstaff staff?").
  Definitions:
{_list(SIGNALS, "    ")}
  Rules:
    - complaint co-fires with the issue signals: a client unhappy about a staff member's work gets BOTH
      staff_performance_issue and complaint; a client resisting a fee gets BOTH price_or_cost_pushback and
      complaint when it voices dissatisfaction. NOT a complaint: a warm, constructive coaching request; a polite
      one-off report of a factual error or a broken link; dissatisfaction with the client's OWN software vendor or
      with another provider the client is leaving.
    - praise needs an evaluation: "she has been a great asset", "we think Cloudstaff are fabulous", "the
      pricing was much more accurate, well done". NOT praise: courtesy thanks for a reply or an action ("thanks
      for the quick response", "appreciate the prompt turnaround", "thank you for all your help"); kind words
      used as an argument while a staff member is dismissed or let go ("there is no issue with her
      performance"); praise of a candidate who has not started (say it in the summary instead).
    - churn_threat is about the ACCOUNT, not one seat: "these concerns will stop all future hires", "we will
      look at leaving if this is not sorted", a hiring freeze with Cloudstaff. NOT churn_threat (these are
      staff_performance_issue / staff_attendance_issue / reduce_staff / replacement_staff): "we disengaged two
      staff for poor performance", "this behaviour is unacceptable", "an attitude problem cannot be fixed",
      "we'd like to begin replacing him due to poor performance", "that should be grounds for disengagement",
      a staff member who did not sign in for a shift, a tool that keeps failing.
    - competitor_or_insourcing: active seats, spend or the vendor relationship move or may move to another
      provider, in-house, onshore or a direct hire (a buyout to employ staff directly counts). NOT: cancelling an
      unfilled job request (unless the client says it is because of Cloudstaff), a prospect comparing vendors,
      or a team moving FROM another provider TO Cloudstaff.
    - Headcount: a staff member ended AND replaced in the same thread is replacement_staff only (headcount is
      unchanged), never reduce_staff. A client ending someone and saying nothing about a replacement is
      reduce_staff. NOT reduce_staff: asking what a buyout would cost, "not sure we'll keep outsourcing", an
      undecided client, or a thread that only settles the final invoice after someone has already left. A former
      client coming back for new staff is add_staff; a prospect's first hires before anyone starts, and routine
      IT setup for a new starter, are NOT add_staff.
    - escalation_to_management: only a conflict or unresolved issue taken to senior managers or directors (by
      either side). NOT an internal ticket type named "HR Escalation", a proactive review without a conflict,
      or a routine pricing approval.
    - price_or_cost_pushback: resistance to Cloudstaff's fees, rates, pay-rise costs or billed charges. NOT a
      salary cap for a candidate during hiring, or choosing a contract tier. May co-fire with
      notice_period_dispute when the notice CHARGES are disputed.
    - staff_attendance_issue needs the CLIENT to be concerned: a routine outage notice from a staff lead that
      the client answers with thanks is not one.
- "signal_emails": one entry per signal in "signals": the signal -> EVERY message that shows it, oldest first,
  as a list of {{"n": <the message's n>, "quote": <max 15 words, copied verbatim from that message>}}. Follow
  the speaker rules above. One message can sit under several signals. {{}} when signals is empty.
- "complaint_target": when complaint is in signals: staff (a placed staff member), cloudstaff (Cloudstaff's
  service, people, billing, processes) or both; otherwise null.
- "complaint_severity": when complaint is in signals, one of:
{_list(COMPLAINT_SEVERITY, "    ")}
  otherwise null. Judge by these facts, not by the topic: a billing complaint is not severe by default and a
  staff-performance complaint is not routine by default.
  Examples:
    - severe_escalation: client demands a 50% fee reduction for poor performance; client disputes notice charges
      and refuses to pay for undelivered service; client chases a missing credit memo three times with no update
      in between; client flags an unresolved performance problem that has dragged on for months.
    - routine_friction: client asks politely whether a credit can be applied after a staffer leaves; a prospect
      pushes back on contract wording and then signs; client is frustrated after one week with no candidates yet;
      client mentions in passing that a previous AM was slow while praising the new one.
- "praise_target": when praise is in signals: staff, cloudstaff or both; otherwise null.
- "reduce_reason": when reduce_staff is in signals, one of the list below; otherwise null. If several reasons are
  given, take the FIRST one in this order:
{_list(REDUCE_REASONS, "    ")}
- "summary": one plain sentence, max 25 words: what the thread is about and how it ends.
- "confidence": 0-1
"""
    head = f"""# Brief v3 ({SCHEMA_VERSION}): label an email thread between Cloudstaff and a client

Cloudstaff places offshore staff (mostly in the Philippines) with client businesses. Each thread starts with a
record line from Cloudstaff's own systems, for example
  [CLIENT_STATUS=existing_client | ACTIVE_SEATS=8 | TENURE_MONTHS=25 | SEATS_CHANGE_90D=+1]
CLIENT_STATUS is one of existing_client (has active staff as of this thread), former_client (had staff earlier,
none active now), not_yet_staffed (no staff active yet as of this thread: may be a prospect, newly signed before
first start date, or never staffed), or unmatched. Trust it over the emails on whether the company had active
staff at the time. Then every message follows in the
order sent (worked out from who replied to whom, then from the times; times are UTC, "(approx.)" = time zone
guessed). Each message has a number n and a sender: Cloudstaff, Cloudstaff staff (a placed offshore staff
member, often writing from an address the client gave them; "Cloudstaff staff?" = probably one), client, or
other. Text between "[Pasted Cloudstaff email ...]" and "[End of pasted Cloudstaff email]" was written by
Cloudstaff, not by the sender shown.

Return one JSON object per thread with exactly these keys:
- "th": copy from the input
"""
    if mode == "tier2":
        body = head + "  (The thread's topic is given in the input as TOPIC=...; use it as context only.)\n" + tier2
    else:
        body = head + tier1 + tier2
    return body + "\nJudge from the content, not the subject line. Write JSONL, one line per thread, in input order.\n"


# ------------------------------------------------------------------------------------------------- CLI
def _check_v2(path: str) -> None:
    import pandas as pd
    l = pd.read_parquet(path)
    recs = [from_v2(r) for r in l.to_dict("records")]
    m = pd.DataFrame(recs)
    print(f"{len(l):,} v2 rows")
    unmapped = l[[(t, s) not in SUBTOPIC_MAP_V2 and s != "other" for t, s in zip(l.llm_topic, l.subtopic)]]
    print("unmapped (topic, subtopic):", unmapped.groupby(["llm_topic", "subtopic"]).size().to_dict())
    n_named = sum(1 for s in SUBTOPICS.values() for k in s if k != "other")
    print(f"v3 subtopics: {n_named} named (+ 'other' per topic), {len(NEW_SUBTOPICS)} new in v3")
    print("v3 subtopic counts:\n" + m.groupby(["topic", "subtopic"]).size().to_string())
    print(f"any_client_friction: {m.any_client_friction.mean():.1%}")
    bad = 0
    for r, d in zip(l.itertuples(), recs):      # dicts, not DataFrame rows: a DataFrame turns None into NaN
        errs = validate_record({"th": int(r.thread_id), "topic": d["topic"], "subtopic": d["subtopic"],
                                "topic_2": d["topic_2"], "nature": d["nature"],
                                "client_sentiment": d["client_sentiment"]}, "tier1")
        bad += bool(errs)
    print(f"Tier 1 fields of mapped v2 rows failing v3 validation: {bad}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("schema")
    p.add_argument("--kind", choices=list(MODELS), default="tier2")
    p = sub.add_parser("brief")
    p.add_argument("--mode", choices=["full", "tier2"], default="full")
    p = sub.add_parser("check-v2")
    p.add_argument("--labels", required=True)
    a = ap.parse_args()
    if a.cmd == "schema":
        print(json.dumps(json_schema(a.kind), indent=1))
    elif a.cmd == "brief":
        sys.stdout.write(brief_v3(a.mode))
    else:
        _check_v2(a.labels)


if __name__ == "__main__":
    main()
