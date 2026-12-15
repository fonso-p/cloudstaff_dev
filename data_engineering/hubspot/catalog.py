"""Rules-based catalog of email threads: what kind of conversation each thread is, and whether it
carries usable client-communication data.

    python catalog.py --signals <dir> --threads <dir> --out <dir>

Writes <out>/thread_catalog.parquet and prints the summary tables.

Thread topic comes from the subject (all subjects in the thread) by the first matching rule below,
so order matters. `worthwhile` = a client is matched, both Cloudstaff and the client wrote, at least
3 messages, not a template / system thread, and not mainly embedded-staff work output. `short_two_way` = the
same with exactly 2 messages (client wrote 10+ words, or a complaint keyword / apology); `useful` = either.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd

TOPICS = [
    ("system", r"quarantine|daily digest|your tasks for today|logged on records|new submission on the hubspot form|"
               r"document group signing|documents are signed|canceled the document|needs to be updated|"
               r"automatic reply|out of office|undeliverable|delivery status|accepted:|declined:|tentative:|"
               r"new time proposed|invitation:|updated invitation|canceled:|cancelled:"),
    ("lead_alert", r"^new lead"),
    ("staff_work_output", r"end of day|\beod\b|daily report|daily update|shift report|daily summary|weekly report|"
                          r"timesheet submission|activity report"),
    ("offboarding_disengagement", r"resign|disengag|terminat|offboard|last day|notice period|replacement|"
                                  r"cancel+ation|reduc(e|tion) (of )?(staff|headcount)|end of (contract|engagement)|buy.?out"),
    ("staff_performance", r"performance|coaching|\bpip\b|incident report|\bnte\b|notice to explain|warning|"
                          r"probation|(3rd|5th|third|fifth)[- ]month review|kpi|quality (concern|issue)"),
    ("compensation_rewards", r"salary|bonus|pay ?rise|pay (increase|review)|incentive|13th month|maternity|"
                             r"budget (request|for approval|approval)|allowance|commission|remuneration|wage"),
    ("attendance_leave", r"absen|\bleave\b|sick|late\b|tardi|attendance|holiday|roster|schedule change|overtime|"
                         r"\bot\b|undertime|power (outage|interruption)|internet (issue|outage)|typhoon|half.?day"),
    ("billing", r"invoice|payment|statement|remittance|overdue|credit note|suspension|refund|billing|\binv-|"
                r"price (increase|review)|rate (increase|review)|direct debit|receipt"),
    ("contract_sow", r"\bsow\b|schedule of work|contract|agreement|\bmsa\b|elevate|signnow|renewal"),
    ("recruitment", r"\bjr-?\d|candidate|interview|endorse|shortlist|job (request|order|description)|\bcv\b|resume|"
                    r"recruit|hiring|vacancy|role\b|position|talent|prescreen|client link"),
    ("onboarding_it", r"onboard|laptop|\bpc\b|equipment|access|login|password|\bvpn\b|\bit\b|setup|set up|"
                      r"new hire|start date|first day|welcome|kick.?off|router|headset|account creation|"
                      r"activation|new starter|macbook|installation|software|monitor|workstation"),
    ("training_development", r"training|course|upskill|certification|workshop|learning|development plan"),
    ("account_management", r"catch.?up|check.?in|\bqbr\b|\bmap\b|account plan|\bnps\b|survey|feedback|"
                           r"introduc|handover|account manager|monthly meeting|review meeting|touch base|"
                           r"point of contact|site visit|office visit|onsite|anniversary|staff query|employee issue"),
    ("sales_prospecting", r"proposal|quote|pricing|demo|cloudstaff solutions|offshore|outsourc|discovery call|"
                          r"follow.?up on our|great connecting|reduc\w+ (cost|admin)|billable hours|scaling"),
]
TOPIC_RES = [(k, re.compile(p, re.I)) for k, p in TOPICS]
SHORT_MIN_WORDS = 10
CS_DISPLAY = re.compile(r"\(\s*[A-Za-z]{3,}\s*\)")  # Cloudstaff display names: "Anna Corazon (AnnaF) Flores"


def topic_of(subjects: list[str]) -> str:
    text = " | ".join(s for s in subjects if isinstance(s, str))
    for k, rx in TOPIC_RES:
        if rx.search(text):
            return k
    return "other"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--signals", type=Path, required=True)
    ap.add_argument("--threads", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    ms = pd.read_parquet(args.signals / "message_signals.parquet")
    th = pd.read_parquet(args.signals / "thread_summary.parquet").set_index("thread_id")

    # embedded staff: party cs_staff (StaffCentral roster, see signals.py), or a client-domain sender whose
    # display name still has the Cloudstaff "(Username)" pattern (staff missing from the roster)
    guessed = ms.party.isin(["client", "client?"]) & ms.from_name.fillna("").str.contains(CS_DISPLAY)
    ms["embedded_staff"] = ms.party.eq("cs_staff") | guessed
    ms["embedded_guess"] = guessed
    g = ms.groupby("thread_id")
    cat = pd.DataFrame({
        "subjects": g.subject.agg(lambda s: list(dict.fromkeys(s.dropna().str.slice(0, 150)))[:5]),
        "template_share": g.template.mean(),
        "embedded_staff_msgs": g.embedded_staff.sum(),
        "embedded_guess_msgs": g.embedded_guess.sum(),
        "other_external_msgs": g.party.agg(lambda s: s.isin(["other_external", "freemail"]).sum()),
        "unknown_msgs": g.party.agg(lambda s: s.eq("unknown").sum()),
        "logged_rows": g.row.nunique(),
        "words_client": g.apply(lambda d: d.own[d.party.isin(["client", "client?"])].fillna("").str.split().str.len().sum()),
    })
    cat = th.join(cat)
    cat["topic"] = cat.subjects.map(topic_of)
    # client_msgs already excludes cs_staff; only the display-name guesses are still counted in it
    real_client = cat.client_msgs - cat.embedded_guess_msgs
    client_side = cat.client_msgs + cat.get("staff_msgs", 0)
    cat["two_way"] = (real_client > 0) & (cat.cs_msgs > 0)
    base = (
        cat.client.notna() & cat.two_way & (cat.template_share < 0.5)
        & ~cat.topic.isin(["system", "lead_alert", "staff_work_output"])
        & (cat.embedded_staff_msgs < client_side.clip(lower=1) * 0.5)
    )
    cat["worthwhile"] = base & (cat.messages >= 3)      # the 2026 v1 definition: unchanged, keeps counts comparable
    # 2-message exchanges (one client email, one Cloudstaff reply): a short complaint or a termination notice
    # with a single reply. Neither worthwhile (3+ messages) nor unanswered (followup.py: no Cloudstaff reply),
    # so they were dropped from both until 2026-12-15. Kept when the client wrote 10+ words or a complaint
    # keyword / apology fires.
    cat["short_two_way"] = base & (cat.messages == 2) & (
        (cat.words_client >= SHORT_MIN_WORDS) | (cat.complaint_kw_msgs > 0) | (cat.apologies > 0))
    cat["useful"] = cat.worthwhile | cat.short_two_way
    cat["tier"] = pd.cut(
        cat.messages.where(cat.useful, 0), [-1, 0, 2, 4, 9, 10_000],
        labels=["not useful", "two (2)", "short (3-4)", "medium (5-9)", "long (10+)"],
    )
    args.out.mkdir(parents=True, exist_ok=True)
    cat.reset_index().drop(columns=["subjects"]).assign(subjects=cat.subjects.map(" | ".join).values) \
        .to_parquet(args.out / "thread_catalog.parquet")

    pd.set_option("display.width", 250)
    print(f"threads {len(cat):,}; logged emails {cat.logged_rows.sum():,}; messages {cat.messages.sum():,}")
    print(f"embedded-staff messages (client domain, Cloudstaff display name): {int(ms.embedded_staff.sum()):,}")
    summ = cat.groupby("topic").agg(
        threads=("messages", "size"), messages=("messages", "sum"), with_client=("client", lambda s: s.notna().mean()),
        two_way=("two_way", "mean"), worthwhile=("worthwhile", "sum"), median_msgs=("messages", "median"),
        complaint_kw_threads=("complaint_kw_msgs", lambda s: (s > 0).sum()), apologies=("apologies", "sum"),
        median_reply_h=("median_reply_hours", "median"), clients=("client", "nunique"),
    ).sort_values("messages", ascending=False)
    print(summ.round(2).to_string())
    w = cat[cat.worthwhile]
    print(f"\nworthwhile threads: {len(w):,} ({len(w) / len(cat):.1%} of threads) holding {w.messages.sum():,} messages "
          f"({w.messages.sum() / cat.messages.sum():.1%}); clients covered {w.client.nunique():,}")
    s = cat[cat.short_two_way]
    print(f"short two-way threads (2 messages): {len(s):,}, {s.client.nunique():,} clients; "
          f"useful = worthwhile + short: {cat.useful.sum():,}, clients covered {cat[cat.useful].client.nunique():,}")
    print(cat.tier.value_counts().sort_index().to_string())


if __name__ == "__main__":
    main()
