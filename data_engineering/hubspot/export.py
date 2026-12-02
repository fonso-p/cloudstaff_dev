"""Write the Hubspot email analysis outputs to an Excel workbook for review.

    python export.py --signals <dir> --catalog <dir> --timeline <dir> --cmp <dir> --out <xlsx>

Sheets:
  README                what each sheet is
  complaints            every LLM-classified candidate (confirmed and rejected), newest first
  client_summary        per client: useful threads, complaints, apologies, reply times, linked meetings/calls/tasks
  threads_useful        the worthwhile threads (client, topic, size, dates, flags)
  topics                thread topic summary
  unmatched_domains     top external email domains with no MyStaff client, with a suggested client to confirm
  timeline_sample       client timelines for the 20 clients with the most confirmed complaints
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import CLOUDSTAFF, FREEMAIL, label, load_clients, registrable  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    for a in ("signals", "catalog", "timeline", "cmp", "out"):
        ap.add_argument(f"--{a}", type=Path, required=True)
    args = ap.parse_args()
    clients = load_clients()
    names = clients.drop_duplicates("shortcode").set_index("shortcode").client_name
    active = set(clients[clients.is_active].shortcode)

    cp = pd.read_parquet(args.cmp / "complaints.parquet")
    comp = cp.sort_values("sent", ascending=False)[[
        "id", "sent", "client", "thread_client", "thread_id", "subject", "from_email", "is_complaint", "target",
        "target_2", "severity", "churn_threat", "disengagement_notice", "not_reason", "evidence", "confidence", "own",
    ]].rename(columns={"own": "message", "thread_client": "shortcode"})
    comp["sent"] = pd.to_datetime(comp.sent).dt.strftime("%Y-%m-%d %H:%M")
    comp["message"] = comp.message.str.slice(0, 2000)

    cat = pd.read_parquet(args.catalog / "thread_catalog.parquet")
    tl = pd.read_parquet(args.timeline / "client_timeline.parquet")
    resp = pd.read_parquet(args.signals / "responses.parquet")
    resp = resp[resp.plausible]

    w = cat[cat.worthwhile]
    y = cp[cp.is_complaint == True]  # noqa: E712
    acts = tl[tl.event.isin(["meeting", "call", "task"])]
    summ = pd.DataFrame({
        "client_name": names,
        "active": pd.Series({k: k in active for k in names.index}),
        "threads_useful": w.groupby("client").size(),
        "messages_useful": w.groupby("client").messages.sum(),
        "complaints": y.groupby("thread_client").size(),
        "complaints_high": y[y.severity == "high"].groupby("thread_client").size(),
        "churn_threats": y[y.churn_threat == True].groupby("thread_client").size(),  # noqa: E712
        "disengagement_notices": cp[cp.disengagement_notice == True].groupby("thread_client").size(),  # noqa: E712
        "apologies": tl[tl.apology.notna()].groupby("client").size(),
        "replies_timed": resp.groupby("client").size(),
        "median_reply_hours": resp.groupby("client").hours.median().round(1),
        "meetings": acts[acts.event == "meeting"].groupby("client").size(),
        "calls": acts[acts.event == "call"].groupby("client").size(),
        "tasks": acts[acts.event == "task"].groupby("client").size(),
        "last_email": tl[tl.event.str.startswith("email")].groupby("client").date.max(),
    })
    summ = summ[summ.threads_useful.notna() | summ.complaints.notna()]
    num = summ.columns.difference(["client_name", "active", "last_email", "median_reply_hours"])
    summ[num] = summ[num].fillna(0).astype(int)
    summ = summ.sort_values(["complaints", "threads_useful"], ascending=False).rename_axis("shortcode").reset_index()

    threads = w[["thread_id", "client", "topic", "messages", "client_msgs", "cs_msgs", "first", "last", "owner",
                 "complaint_kw_msgs", "apologies", "median_reply_hours", "subjects"]].copy()
    threads.insert(2, "client_name", threads.client.map(names))
    threads["complaints"] = threads.thread_id.map(y.groupby("thread_id").size()).fillna(0).astype(int)
    threads = threads.sort_values(["client", "first"])

    topics = cat.groupby("topic").agg(threads=("messages", "size"), useful=("worthwhile", "sum"),
                                      messages=("messages", "sum"), two_way_share=("two_way", "mean"),
                                      clients=("client", "nunique")).sort_values("messages", ascending=False)
    topics["confirmed_complaints"] = topics.index.map(
        y.merge(cat[["thread_id", "topic"]], on="thread_id").topic.value_counts()).fillna(0).astype(int)
    topics["two_way_share"] = topics.two_way_share.round(2)

    # unmatched external domains, with a fuzzy suggestion from client websites / names
    ms = pd.read_parquet(args.signals / "message_signals.parquet", columns=["party", "from_email"])
    dom = ms[ms.party.eq("other_external")].from_email.str.split("@").str[-1].map(registrable)
    dom = dom[~dom.isin(FREEMAIL | CLOUDSTAFF)].value_counts().head(150)
    cand = clients.dropna(subset=["dom"])
    keys = {**{label(d): sc for d, sc in zip(cand.dom, cand.shortcode)},
            **{n.lower().replace(" ", "")[:20]: sc for n, sc in zip(clients.client_name.fillna(""), clients.shortcode) if n}}
    rows = []
    for d, n in dom.items():
        lab = label(d)
        best = difflib.get_close_matches(lab, list(keys), n=1, cutoff=0.6)
        sc = keys[best[0]] if best else None
        rows.append({"email_domain": d, "messages": n, "suggested_shortcode": sc,
                     "suggested_client": names.get(sc) if sc else None, "confirm_shortcode": ""})
    unmatched = pd.DataFrame(rows)

    top = summ.head(20).shortcode
    tls = tl[tl.client.isin(top)].copy()
    tls["when"] = tls.sent.dt.strftime("%Y-%m-%d %H:%M").fillna(tls.date.dt.strftime("%Y-%m-%d"))
    tls = tls[["client", "client_name", "when", "event", "owner", "thread_id", "title", "apology", "is_complaint",
               "target", "severity", "churn_threat", "link"]]

    readme = pd.DataFrame({"sheet": ["complaints", "client_summary", "threads_useful", "topics", "unmatched_domains",
                                     "timeline_sample"],
                           "what": [
        "All 3,840 keyword candidates with the LLM label (is_complaint, target, severity, churn threat) and the quoted evidence.",
        "Per client: useful email threads, confirmed complaints, apologies, Cloudstaff reply time, linked meetings/calls/tasks.",
        "Threads with a matched client, both sides writing, 3+ messages, not mass mail or system mail.",
        "What the threads are about (subject rules) and how much of each is useful.",
        "Busiest external email domains with no MyStaff client match. Fill confirm_shortcode to add them to the matching.",
        "Full timeline (emails, meetings, calls, tasks) for the 20 clients with the most confirmed complaints.",
    ]})
    with pd.ExcelWriter(args.out, engine="xlsxwriter") as xw:
        for name, df in [("README", readme), ("complaints", comp), ("client_summary", summ),
                         ("threads_useful", threads), ("topics", topics.reset_index()),
                         ("unmatched_domains", unmatched), ("timeline_sample", tls)]:
            for c in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[c]):
                    df[c] = df[c].dt.tz_localize(None) if getattr(df[c].dt, "tz", None) else df[c]
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.freeze_panes(1, 0)
            ws.autofilter(0, 0, len(df), len(df.columns) - 1)
            ws.set_column(0, len(df.columns) - 1, 16)
        xw.sheets["README"].set_column(1, 1, 120)
    print(f"wrote {args.out}: complaints {len(comp):,}, clients {len(summ):,}, threads {len(threads):,}, "
          f"timeline rows {len(tls):,}")


if __name__ == "__main__":
    main()
