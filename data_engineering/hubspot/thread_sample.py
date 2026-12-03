"""LLM reading of a sample of useful threads, to test the subject-line topic rules and find what
the categories miss. Run by in-session Claude agents (no API key), like complaints.py.

    python thread_sample.py prep  --work <scratch> --out <work>/tsample [--n 400] [--batches 8]
        writes brief.md, batches/bNN.jsonl (one thread digest per line), sample.parquet
    (agents read brief.md + one batch, write out/bNN.jsonl)
    python thread_sample.py merge --out <work>/tsample
        validates, joins to the rule labels, prints rule-vs-LLM agreement and what the LLM found,
        writes labels.parquet
    python thread_sample.py compare --out <work>/tsample --other out_haiku
        agreement of a second model's labels (e.g. Haiku) with the reference labels in out/
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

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
- "topic_2": a second topic if the thread clearly covers two, else null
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


def digest(msgs: pd.DataFrame, max_msg: int = 600, max_total: int = 6000) -> list[dict]:
    out, total = [], 0
    for r in msgs.itertuples():
        t = re.sub(r"\n{2,}", "\n", trim_sig(r.own or "")).strip()[:max_msg]
        who = {"cloudstaff": "Cloudstaff", "client": "client", "client?": "client"}.get(r.party, r.party)
        name = next((x for x in (r.from_name, r.from_email) if isinstance(x, str) and x.strip()), "?")
        out.append({"when": str(r.sent)[:16], "from": f"{who} ({name})", "text": t})
        total += len(t)
        if total > max_total:
            out.append({"when": "", "from": "", "text": f"[... {len(msgs) - len(out)} more messages not shown]"})
            break
    return out


def prep(args) -> None:
    W = args.work
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet")
    ms = pd.read_parquet(W / "signals" / "message_signals.parquet")
    names = load_clients().drop_duplicates("shortcode").set_index("shortcode").client_name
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
    (out / "brief.md").write_text(BRIEF, encoding="utf-8")
    lines = []
    for r in s.itertuples():
        g = by.get(r.thread_id)
        lines.append({"th": int(r.thread_id), "client": names.get(r.client, r.client),
                      "subjects": r.subjects[:300], "messages": digest(g) if g is not None else []})
    for b in range(args.batches):
        with open(out / "batches" / f"b{b:02d}.jsonl", "w", encoding="utf-8") as f:
            for d in lines[b::args.batches]:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
    s.drop(columns=["subjects"]).assign(subjects=s.subjects.values).to_parquet(out / "sample.parquet")
    print(f"{len(s)} threads in {args.batches} batches; allocation: {alloc.to_dict()}")


def read_labels(folder: Path) -> tuple[dict, list]:
    """Valid label records by thread id, and the invalid ones, from one agent output folder."""
    got, bad = {}, []
    for p in sorted(folder.glob("b??.jsonl")):
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                bad.append((p.stem, "not json"))
                continue
            errs = []
            if set(d) != set(KEYS):
                errs.append(f"keys {sorted(set(d) ^ set(KEYS))}")
            if d.get("topic") not in TOPICS:
                errs.append("topic")
            if d.get("stage") not in STAGES:
                errs.append("stage")
            if d.get("outcome") not in OUTCOMES:
                errs.append("outcome")
            if not isinstance(d.get("signals"), list) or any(x not in SIGNALS for x in d.get("signals", [])):
                errs.append("signals")
            if d.get("client_sentiment") not in SENTIMENT:
                errs.append("sentiment")
            if d.get("nature") not in NATURE:
                errs.append("nature")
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
    wt = s.weight.reindex(ids)
    print(f"compared on {len(ids)} threads (reference = out/)\n")
    rows = []
    for col in ("topic", "stage", "outcome", "client_sentiment", "nature"):
        eq = a[col] == b[col]
        rows.append({"field": col, "agree": eq.mean(), "agree_weighted": (eq * wt).sum() / wt.sum()})
    loose = (a.topic == b.topic) | (a.topic == b.topic_2) | (a.topic_2.notna() & (a.topic_2 == b.topic))
    rows.append({"field": "topic (main or second)", "agree": loose.mean(), "agree_weighted": (loose * wt).sum() / wt.sum()})
    print(pd.DataFrame(rows).round(3).to_string(index=False))
    print("\nsignals: reference count, other-model count, both, recall (other finds ref), precision")
    srows = []
    for sg in SIGNALS:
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


def merge(args) -> None:
    out = args.out
    s = pd.read_parquet(out / "sample.parquet").set_index("thread_id")
    got, bad = {}, []
    for p in sorted((out / "out").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                bad.append((p.stem, "not json"))
                continue
            errs = []
            if set(d) != set(KEYS):
                errs.append(f"keys {sorted(set(d) ^ set(KEYS))}")
            if d.get("topic") not in TOPICS:
                errs.append("topic")
            if d.get("stage") not in STAGES:
                errs.append("stage")
            if d.get("outcome") not in OUTCOMES:
                errs.append("outcome")
            if not isinstance(d.get("signals"), list) or any(x not in SIGNALS for x in d.get("signals", [])):
                errs.append("signals")
            if d.get("client_sentiment") not in SENTIMENT:
                errs.append("sentiment")
            if d.get("nature") not in NATURE:
                errs.append("nature")
            if errs:
                bad.append((p.stem, d.get("th"), ";".join(errs)))
            else:
                got[int(d["th"])] = d
    missing = sorted(set(s.index) - set(got))
    print(f"valid {len(got)} / {len(s)}; invalid {len(bad)}; missing {len(missing)}")
    for b in bad[:10]:
        print("  ", b)
    lab = pd.DataFrame(got.values()).set_index("th")
    j = s.join(lab, rsuffix="_llm", how="inner")
    j = j.rename(columns={"topic_llm": "llm_topic"}) if "topic_llm" in j else j
    j["rule_topic"] = s.topic.reindex(j.index)
    j["llm_topic"] = lab.topic.reindex(j.index)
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
    p = sub.add_parser("merge")
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("compare")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--other", default="out_haiku", help="folder (inside --out) with the second model's labels")
    p.add_argument("--ref", default="out", help="folder (inside --out) with the reference labels")
    args = ap.parse_args()
    {"prep": prep, "merge": merge, "compare": compare}[args.cmd](args)


if __name__ == "__main__":
    main()
