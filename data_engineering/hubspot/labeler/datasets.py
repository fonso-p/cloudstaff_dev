"""What the labeller offers: the HubSpot hand-labelling workbooks, plus any workbook that carries its own spec.

A dataset spec is a plain dict, sent to the page as JSON:

    id, title, description
    file, sheet         the workbook and the sheet with one row per item
    key                 column(s) that identify a row; labels follow the key, so a rebuilt workbook keeps them
    make, score         commands that create the workbook / score the filled labels (shown on the page)
    show                display blocks, top to bottom (see BLOCK KINDS below)
    fields              the questions; each answer is written to its own column of the sheet
    reveal              model columns, shown only after a row is done and "Show model answers" is on
    reveal_sheet        {"sheet": ..., "key": ...}: take the reveal columns from another sheet (prefixed "model:")
    compare             [{"col": human col, "model": model col, "kind": "eq" | "contains"}] to mark agreement
    thread_col          a column holding a thread id: adds a "Show the whole thread" button (key T)
    mark_col            a column holding the message key (mkey) to highlight in that thread
    thread_highlight    a column whose value is marked in yellow wherever it appears in the thread
    lookup              {"file": parquet, "key": col, "cols": [...]}: add columns the sheet lacks (e.g. thread_id)
    group_col           a column to filter rows by

BLOCK KINDS: title {col} · meta {cols: [[col, label]]} · text {col, label, muted?, highlight?} ·
thread {col, highlight?} · list {col, label, sep} · kv {label, cols: [[col, label]]}

FIELD TYPES:
    choice  {col, label, options: [{value, label?, help?, key?}], required?, when?, help?, prompt_alt?}
    text    {col, label}                                  free text, never required
    flags   {cols: [...], label, options: [{value=col, label, help}], required?}  ticked = Y, the rest N
    code    {col, label, options, special, suggest_col, suggest_label_col, required?}  shortcode lookup
    when    {col: [values]}: ask only when another answer has one of these values (else the cell is cleared)
    prompt_alt  {"if_blank": col, "label": ...}: a different question when that column is empty;
                labels can use {column} placeholders.

To add a dataset: add a builder to BUILTIN below, or give a workbook a `_labeler` sheet whose cell A1 holds
the spec as JSON (without `file`): the labeller finds every such workbook in the HubSpot folder.
`labeler.py make-threads` writes one of those for any list of full-run threads.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "explorer"))
sys.path.insert(0, str(HERE.parents[1]))
from _xl import DATA_DIR  # noqa: E402

WORK = DATA_DIR / "Hubspot email analysis" / "work"
RUN = WORK / "full_run"
MESSAGES = WORK / "pipeline" / "signals" / "message_signals.parquet"   # every message of every thread, for "whole thread"
# LABELER_HUB points the workbooks and labels at another folder (a copy, for trying the tool out)
HUB = Path(os.environ.get("LABELER_HUB") or DATA_DIR / "Hubspot email analysis")
LABELS_DIR = HUB / "labels"
SPEC_SHEET = "_labeler"

YN = [{"value": "Y", "label": "Yes", "key": "y"}, {"value": "N", "label": "No", "key": "n"}]
YNU = [{"value": "y", "label": "Yes", "key": "y"}, {"value": "n", "label": "No", "key": "n"},
       {"value": "unsure", "label": "Unsure", "key": "u"}]

TARGET_HELP = {
    "staff_performance": "quality of work, mistakes, productivity, skills of the staff member",
    "staff_attendance": "absences, lateness, availability, unplanned leave, outages at home",
    "staff_conduct": "behaviour, honesty, policy breach, the staff member's manner",
    "recruitment": "slow or poor candidates, interview process, replacement delays",
    "responsiveness": "Cloudstaff slow to reply, no follow-up, chasing for answers",
    "account_management": "communication, handling of an issue, broken promises, lack of support",
    "billing": "invoices, overcharging, price or rate increases, credits, payment disputes",
    "it_systems": "equipment, IT setup, access, security tools, connectivity from Cloudstaff",
    "onboarding_offboarding": "start dates, setup delays, handover, offboarding process",
    "contract": "terms, notice period, SOW, buy-out",
    "other": "none of the above",
}
SEVERITY = [{"value": "low", "help": "mild irritation, polite concern"},
            {"value": "medium", "help": "clear dissatisfaction, asks for a fix"},
            {"value": "high", "help": "escalation to management, strong language, demands refund or credit, threat to leave"}]
SIGNAL_HELP = {
    "complaint": "the CLIENT is unhappy with Cloudstaff's service, a staff member, billing or a process, and says so",
    "add_staff": "an existing client asks for, approves or confirms MORE headcount (not a replacement)",
    "replacement_staff": "hiring someone to replace a staff member who left or is leaving",
    "reduce_staff": "the client ends, cuts or won't replace staff, or ends the contract: headcount goes down",
    "competitor_or_insourcing": "work is leaving or may leave Cloudstaff: another provider, in-house, direct hire, cheaper quote",
    "notice_period_dispute": "the client disputes or pushes back on the notice period or its charges (e.g. 90-day notice)",
    "payment_problem": "invoice overdue, payment failed or bounced, suspension for non-payment",
    "price_or_cost_pushback": "the client questions or resists price, rates, a pay rise cost or fees",
    "staff_performance_issue": "concern about a staff member's work quality or conduct",
    "staff_concern": "a Cloudstaff staff member raises a problem: equipment, pay, workload, treatment",
    "escalation_to_management": "the issue is raised to a manager or director on either side",
    "praise": "the client praises Cloudstaff or a staff member",
    "staff_attendance_issue": "concern about absence, lateness, unplanned leave or outages",
    "urgent_request": "the client marks something as urgent / ASAP / today",
}


def opts(values, help: dict | None = None) -> list[dict]:
    return [{"value": v, "help": (help or {}).get(v, "")} for v in values]


def complaints() -> dict:
    from complaints import TARGETS
    return {
        "id": "complaints", "title": "Client complaints",
        "description": "Is this client message a complaint about Cloudstaff or its staff? Blind: the classifier's "
                       "answer stays hidden unless you switch on 'Show model answers'.",
        "file": HUB / "Client complaints - validation sample.xlsx", "sheet": "sample", "key": ["id"],
        "make": 'python data_engineering/hubspot/complaints.py sample --work "<OneDrive>/work/complaints_llm" --out "<this file>"',
        "score": 'python data_engineering/hubspot/complaints.py score --work "<OneDrive>/work/complaints_llm" --human "<this file>"',
        "show": [
            {"kind": "title", "col": "subject"},
            {"kind": "meta", "cols": [["client", "Client"], ["date", "Date"], ["sample_id", "Sample"]]},
            {"kind": "text", "col": "context (previous message)", "label": "Previous message (context only)", "muted": True},
            {"kind": "text", "col": "message", "label": "Message to judge"},
        ],
        "thread_col": "thread_id", "mark_col": "mkey",
        "lookup": {"file": str(WORK / "complaints_llm" / "complaints.parquet"), "key": "id", "cols": ["thread_id", "mkey"]},
        "fields": [
            {"type": "choice", "col": "human_is_complaint (Y/N)", "label": "Is this message a complaint?", "required": True,
             "options": YN,
             "help": "Dissatisfaction, frustration or concern about Cloudstaff or its staff, a problem they caused that "
                     "needs fixing, or impatient chasing. Ending staff alone is not; disputing a charge is. Judge only "
                     "the message, not quoted older text."},
            {"type": "choice", "col": "human_target", "label": "What is it about?", "required": True,
             "when": {"human_is_complaint (Y/N)": ["Y"]}, "options": opts(TARGETS, TARGET_HELP)},
            {"type": "choice", "col": "human_severity", "label": "How severe?", "required": True,
             "when": {"human_is_complaint (Y/N)": ["Y"]}, "options": SEVERITY},
            {"type": "choice", "col": "human_churn_threat (Y/N)", "label": "Does the client threaten to end or reduce staff because of a problem?",
             "required": True, "options": YN},
            {"type": "text", "col": "reviewer_comment", "label": "Comment (optional)"},
        ],
        "reveal": ["model_is_complaint", "model_target", "model_severity", "model_churn_threat", "model_evidence", "stratum"],
        "compare": [{"col": "human_is_complaint (Y/N)", "model": "model_is_complaint", "kind": "eq"},
                    {"col": "human_target", "model": "model_target", "kind": "eq"},
                    {"col": "human_severity", "model": "model_severity", "kind": "eq"},
                    {"col": "human_churn_threat (Y/N)", "model": "model_churn_threat", "kind": "eq"}],
    }


def staff_mentions() -> dict:
    return {
        "id": "staff_mentions", "title": "Staff mentions",
        "description": "Is a name in an email linked to the right Cloudstaff staff member? And where the matcher left a "
                       "name unlinked, was that right?",
        "file": HUB / "Staff mentions - validation sample.xlsx", "sheet": "check", "key": ["thread_id", "mkey"],
        "make": 'python data_engineering/hubspot/staff_mentions.py --work "<OneDrive>/work/pipeline" --sample-only',
        "score": 'python data_engineering/hubspot/staff_mentions.py --work "<OneDrive>/work/pipeline" --score',
        "show": [
            {"kind": "title", "col": "written"},
            {"kind": "meta", "cols": [["client", "Client"], ["when", "Sent"], ["party", "Written by"],
                                      ["context", "Where"], ["stratum", "Type"], ["how", "Resolved by"]]},
            {"kind": "text", "col": "snippet", "label": "Where the name appears", "highlight": "written"},
            {"kind": "kv", "label": "The matcher's answer",
             "cols": [["status", "Status"], ["staff_name", "Linked to"], ["csid", "CSID"], ["username", "Username"]]},
            {"kind": "list", "col": "candidate_names", "label": "Staff with this name at the client", "sep": "; "},
        ],
        "thread_col": "thread_id", "mark_col": "mkey", "thread_highlight": "written", "group_col": "stratum",
        "fields": [
            {"type": "choice", "col": "correct (y/n/unsure)", "required": True, "options": YNU,
             "label": "Is “{written}” {staff_name} ({csid})?",
             "prompt_alt": {"if_blank": "staff_name", "label": "“{written}” was left unlinked ({status}). Was that right?"},
             "help": "n: say who it really is in the note if you can tell."},
            {"type": "text", "col": "note", "label": "Note (optional)"},
        ],
    }


def thread_validation() -> dict:
    from schema_v3 import (COMPLAINT_SEVERITY, COMPLAINT_TARGETS, NATURE, PRAISE_TARGETS, REDUCE_REASONS, SENTIMENT,
                           SIGNALS, SUBTOPICS, TOPICS)
    from validate import CHECK_SIGNALS
    subs = [{"value": s, "help": f"{t}: {h}"} for t, ss in SUBTOPICS.items() for s, h in ss.items() if s != "other"]
    subs = list({o["value"]: o for o in subs}.values()) + [{"value": "other", "help": "none of the topic's subtopics"}]
    subs_by_topic = {t: opts(ss, ss) for t, ss in SUBTOPICS.items()}
    return {
        "id": "threads", "title": "Thread labels",
        "description": "Label whole email threads with schema v3 (topic, subtopic, nature, sentiment, signals and their "
                       "details). The first line of each thread is the client's record at the time. Blind: the "
                       "model's labels are in a hidden sheet.",
        "file": HUB / "Thread labels - validation sample.xlsx", "sheet": "validate", "key": ["th"],
        "make": 'python data_engineering/hubspot/models/build_training_table.py  then  '
                'python data_engineering/hubspot/validate.py sample',
        "score": "python data_engineering/hubspot/validate.py score --split test",
        "show": [{"kind": "meta", "cols": [["client", "Client"], ["th", "Thread"]]},
                 {"kind": "thread", "col": "thread"}],
        "thread_col": "th",
        "fields": [
            {"type": "choice", "col": "topic", "label": "Main topic", "required": True, "options": opts(TOPICS, TOPICS)},
            {"type": "choice", "col": "subtopic", "label": "Subtopic (of the main topic)", "required": True,
             "options": subs, "options_by": {"col": "topic", "map": subs_by_topic}},
            {"type": "choice", "col": "topic_2", "label": "Second, different topic (optional)", "options": opts(TOPICS, TOPICS)},
            {"type": "choice", "col": "nature", "label": "Who is talking?", "required": True, "options": opts(NATURE, NATURE)},
            {"type": "choice", "col": "client_sentiment", "label": "Client's tone overall", "required": True,
             "options": opts(SENTIMENT)},
            {"type": "flags", "cols": CHECK_SIGNALS, "label": "Which of these does the thread show?", "required": True,
             "options": [{"value": s, "help": SIGNALS[s]} for s in CHECK_SIGNALS]},
            {"type": "choice", "col": "complaint_target", "label": "Complaint about whom?", "required": True,
             "when": {"complaint": ["Y"]}, "options": opts(COMPLAINT_TARGETS)},
            {"type": "choice", "col": "complaint_severity", "label": "How severe?", "required": True,
             "when": {"complaint": ["Y"]}, "options": opts(COMPLAINT_SEVERITY, COMPLAINT_SEVERITY)},
            {"type": "choice", "col": "praise_target", "label": "Praise for whom?", "required": True,
             "when": {"praise": ["Y"]}, "options": opts(PRAISE_TARGETS)},
            {"type": "choice", "col": "reduce_reason", "label": "Why is staff being reduced?", "required": True,
             "when": {"reduce_staff": ["Y"]}, "options": opts(REDUCE_REASONS, REDUCE_REASONS)},
            {"type": "text", "col": "notes", "label": "Notes (optional)"},
        ],
        "reveal_sheet": {"sheet": "model", "key": "th"},
        "reveal": ["model:pool", "model:topic", "model:subtopic", "model:nature", "model:client_sentiment",
                   "model:signals", "model:praise_target", "model:reduce_reason"],
        "compare": [{"col": c, "model": f"model:{c}", "kind": "eq"}
                    for c in ["topic", "subtopic", "nature", "client_sentiment", "praise_target", "reduce_reason"]]
                   + [{"col": s, "model": "model:signals", "kind": "contains"} for s in CHECK_SIGNALS if s != "churn_threat"],
    }


def domains() -> dict:
    from clients import GAPS_XLSX, NOT_CLIENT, load_clients
    try:
        c = load_clients().sort_values(["is_active", "client_name"], ascending=[False, True])
        options = [{"value": r.shortcode, "label": f"{r.client_name}{'' if r.is_active else ' (inactive)'}"}
                   for r in c.itertuples() if isinstance(r.shortcode, str)]
    except Exception as e:  # the client list is only for the lookup; the page still works without it
        print(f"domains: client list not loaded ({e}); any shortcode will be accepted")
        options = []
    return {
        "id": "domains", "title": "Unmatched client domains",
        "description": "Which MyStaff client does each busy email domain belong to? Type the shortcode, take the "
                       "suggestion, or mark it as not a client.",
        "file": HUB / GAPS_XLSX.name, "sheet": "unmatched_domains", "key": ["email_domain"],
        "make": 'python data_engineering/hubspot/gaps.py --work "<OneDrive>/work/pipeline" --run "<OneDrive>/work/full_run"',
        "score": "Then re-run signals.py -> catalog.py (and timeline.py), and thread_sample.py prep --all --append "
                 "for the newly matched threads (see clients.py).",
        "show": [
            {"kind": "title", "col": "email_domain"},
            {"kind": "meta", "cols": [["messages", "Messages"], ["threads", "Threads"], ["senders", "Senders"],
                                      ["first_seen", "First seen"], ["last_seen", "Last seen"]]},
            {"kind": "kv", "label": "Name match suggestion",
             "cols": [["suggested_shortcode", "Shortcode"], ["suggested_client", "Client"]]},
            {"kind": "list", "col": "example_subjects", "label": "Example subjects", "sep": " | "},
        ],
        "fields": [
            {"type": "code", "col": "confirm_shortcode", "label": "Which client is this?", "required": True,
             "options": options, "suggest_col": "suggested_shortcode", "suggest_label_col": "suggested_client",
             "special": [{"value": NOT_CLIENT, "label": "Not a client (vendor, prospect, personal email)", "key": "x"}]},
        ],
    }


BUILTIN = [complaints, staff_mentions, thread_validation, domains]


def all_specs() -> list[dict]:
    """Built-in specs, then any workbook in the HubSpot folder with a `_labeler` sheet."""
    specs, seen = [], set()
    for build in BUILTIN:
        try:
            s = build()
        except Exception as e:
            print(f"dataset {build.__name__} not available: {e}")
            continue
        specs.append(s)
        seen.add(Path(s["file"]).resolve())
    for p in sorted(HUB.glob("*.xlsx")):
        if p.name.startswith("~$") or p.resolve() in seen:
            continue
        spec = read_embedded_spec(p)
        if spec:
            spec["file"] = p
            specs.append(spec)
    for s in specs:
        s["file"] = str(s["file"])
    return specs


def read_embedded_spec(path: Path) -> dict | None:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True)
    except Exception:
        return None
    try:
        if SPEC_SHEET not in wb.sheetnames:
            return None
        cell = next(wb[SPEC_SHEET].iter_rows(min_row=1, max_row=1, max_col=1, values_only=True))[0]
        return json.loads(cell) if cell else None
    except Exception as e:
        print(f"{path.name}: bad {SPEC_SHEET} sheet ({e})")
        return None
    finally:
        wb.close()
