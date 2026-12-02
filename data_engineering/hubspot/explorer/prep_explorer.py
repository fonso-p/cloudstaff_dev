"""Build the JSON for the Client Thread Explorer (explorer_template.html).

    python prep_explorer.py --work <scratch dir with signals/ timeline/ catalog/ cmp/ other/> --out explorer.json

What goes in (kept small enough to embed in one HTML file):
  complaints   every confirmed client complaint with the response measures:
                 email reply time (exact, from the time-zone-corrected reply pair, else approximate = next
                 Cloudstaff message in the thread), first call/meeting/call-mention for the client within
                 30 days, first response channel, whether Cloudstaff's reply apologised
  threads      every useful thread (summary row) + every complaint thread (summary row)
  messages     the messages of complaint threads, with labels and text (trimmed)
  acts         calls / meetings / tasks / call mentions for clients that have complaints
  replies      every timed Cloudstaff reply to a client message (overall response-time metrics)
  clients      per-client summary and monthly counts
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from clients import load_clients  # noqa: E402
from signals import client_tz  # noqa: E402

TEXT_DEFAULT, TEXT_COMPLAINT, TEXT_REPLY = 300, 1500, 900
ACT_WINDOW_DAYS = 30


SIG_LINES = re.compile(
    r"(?im)^\s*(\[\s*$|direct line:|mobile:|phone:|tel:|find me on linkedin|(us|au|uk|nz|ph)\s*$|"
    r"\+?\(?\d[\d\s().-]{7,}\s*$|www\.|disclaimer|confidentiality notice|this email and any attachments)"
)


def trim_sig(text: str) -> str:
    """Display only: cut the message at the first signature-looking line (after the opening 20 characters)."""
    t = str(text or "")
    m = SIG_LINES.search(t, 20)
    return t[: m.start()].rstrip() if m else t


def region_of(tz: str | None) -> str:
    if not isinstance(tz, str):
        return "Unknown"
    if tz.startswith("Australia"):
        return "Australia"
    if tz.startswith("America"):
        return "Americas"
    if tz.startswith("Europe"):
        return "Europe"
    if tz == "Asia/Manila":
        return "Philippines"
    if tz.startswith("Pacific"):
        return "New Zealand"
    return "Asia / other"


def clean(v):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        f = float(v)
        return None if math.isnan(f) else round(f, 2)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (pd.Timestamp, dt.datetime)):
        return None if pd.isna(v) else v.strftime("%Y-%m-%d %H:%M")
    if v is pd.NA or v is pd.NaT:
        return None
    return v


def records(df: pd.DataFrame) -> list[dict]:
    return [{k: clean(v) for k, v in r.items()} for r in df.to_dict("records")]


def columns(df: pd.DataFrame) -> dict:
    """Column arrays (keys stored once); the page turns them back into row objects."""
    return {c: [clean(v) for v in df[c].tolist()] for c in df.columns}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    W = args.work

    clients = load_clients()
    tzs = client_tz(clients)
    cl = clients.drop_duplicates("shortcode").set_index("shortcode")
    ms = pd.read_parquet(W / "signals" / "message_signals.parquet")
    cp = pd.read_parquet(W / "cmp" / "complaints.parquet")
    resp = pd.read_parquet(W / "signals" / "responses.parquet")
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet")
    tl = pd.read_parquet(W / "timeline" / "client_timeline.parquet")
    qa = []

    y = cp[cp.is_complaint == True].copy()  # noqa: E712
    y["sent"] = pd.to_datetime(y.sent)
    comp_threads = set(y.thread_id)
    comp_clients = set(y.thread_client.dropna())
    qa += [{"step": "Keyword complaint candidates (client messages)", "rows": len(cp)},
           {"step": "Confirmed complaints (LLM)", "rows": len(y)},
           {"step": "Threads with a confirmed complaint", "rows": len(comp_threads)},
           {"step": "Clients with a confirmed complaint", "rows": len(comp_clients)}]

    # ---- messages of complaint threads; date-only messages sort at the end of their day
    m = ms[ms.thread_id.isin(comp_threads)].copy()
    m["sent"] = pd.to_datetime(m.sent)
    m["sort_t"] = m.sent.where(~m.sent_is_date_only, m.sent.dt.normalize() + pd.Timedelta(hours=23, minutes=59))
    m = m.sort_values(["thread_id", "sort_t", "pos"], ascending=[True, True, False])
    lab = y.drop_duplicates("mkey").set_index("mkey")
    m["complaint"] = m.mkey.map(lab.target)
    m["severity"] = m.mkey.map(lab.severity)
    m["churn"] = m.mkey.map(lab.churn_threat)
    m["evidence"] = m.mkey.map(lab.evidence)
    allc = cp.drop_duplicates("mkey").set_index("mkey")
    m["diseng"] = m.mkey.map(allc.disengagement_notice)
    rp = resp[resp.plausible].drop_duplicates("reply_mkey").set_index("reply_mkey")
    m["reply_h"] = m.mkey.map(rp.hours)
    first_reply_to_complaint = set(resp[resp.client_mkey.isin(y.mkey)].reply_mkey)
    lim = np.where(m.complaint.notna(), TEXT_COMPLAINT, np.where(m.mkey.isin(first_reply_to_complaint), TEXT_REPLY, TEXT_DEFAULT))
    m["text"] = [trim_sig(t)[:n] for t, n in zip(m.own, lim)]
    m["party"] = m.party.str.replace("?", "", regex=False)
    m["who"] = m.from_name.fillna("").where(m.from_name.fillna("").str.len() > 1, m.from_email)
    msgs = m[["thread_id", "sent", "sent_is_date_only", "party", "who", "from_email", "subject", "complaint", "severity",
              "churn", "diseng", "apology", "reply_h", "evidence", "text"]].rename(columns={
        "thread_id": "th", "sent_is_date_only": "dateonly", "from_email": "email", "subject": "subj"})
    msgs["sent"] = m.sort_t.dt.strftime("%Y-%m-%d %H:%M")
    # subject only where it changes within the thread; email only when the display name is missing
    same = msgs.subj.fillna("").eq(msgs.groupby("th").subj.shift(1).fillna("")) & msgs.th.eq(msgs.th.shift(1))
    msgs.loc[same, "subj"] = None
    msgs.loc[msgs.who.fillna("").ne(msgs.email.fillna("")) & msgs.who.notna(), "email"] = None
    qa.append({"step": "Messages in complaint threads (embedded with text)", "rows": len(msgs)})

    # ---- activities for complaint clients
    acts = tl[tl.client.isin(comp_clients) & tl.event.isin(["meeting", "call", "task", "call (mentioned in email)"])].copy()
    acts["kind"] = acts.event.map({"meeting": "meeting", "call": "call", "task": "task", "call (mentioned in email)": "call_mention"})
    acts["logged"] = acts.logged_call_same_day
    acts = acts[["client", "date", "kind", "owner", "thread_id", "title", "detail", "link", "logged"]].rename(columns={"thread_id": "th"})
    acts["date"] = acts.date.dt.strftime("%Y-%m-%d")
    acts["detail"] = acts.detail.fillna("").str.slice(0, 500)
    qa.append({"step": "Calls / meetings / tasks / call mentions for complaint clients", "rows": len(acts)})

    # ---- response to each complaint
    th_msgs = {k: g for k, g in m.groupby("thread_id")}
    act_by_client = {k: g for k, g in tl[tl.event.isin(["meeting", "call", "call (mentioned in email)"])].groupby("client")}
    exact = resp[resp.plausible].sort_values("hours").drop_duplicates("client_mkey").set_index("client_mkey")
    rows = []
    for r in y.itertuples():
        g = th_msgs.get(r.thread_id)
        rec = {"id": r.id, "th": r.thread_id, "client": r.thread_client, "sent": r.sent, "target": r.target,
               "target2": r.target_2, "severity": r.severity, "churn": bool(r.churn_threat),
               "diseng": bool(r.disengagement_notice), "evidence": r.evidence, "subj": r.subject,
               "email_h": None, "email_exact": False, "reply_apology": None, "replier": None,
               "call_days": None, "meet_days": None, "first": "none"}
        if r.mkey in exact.index:
            e = exact.loc[r.mkey]
            rec.update(email_h=float(e.hours), email_exact=True, replier=e.replier)
        if g is not None:
            after = g[(g.party == "cloudstaff") & (g.sort_t > r.sent)]
            if len(after):
                nx = after.iloc[0]
                rec["reply_apology"] = nx.apology
                rec["replier"] = rec["replier"] or nx.from_email
                if rec["email_h"] is None:
                    rec["email_h"] = round((nx.sort_t - r.sent).total_seconds() / 3600, 2)
        a = act_by_client.get(r.thread_client)
        d0 = r.sent.normalize()
        if a is not None:
            win = a[(a.date >= d0) & (a.date <= d0 + pd.Timedelta(days=ACT_WINDOW_DAYS))]
            calls = win[win.event.isin(["call", "call (mentioned in email)"])]
            meets = win[win.event.eq("meeting")]
            if len(calls):
                rec["call_days"] = int((calls.date.min() - d0).days)
            if len(meets):
                rec["meet_days"] = int((meets.date.min() - d0).days)
        # first channel: email if replied on/before the first call/meeting day
        opts = []
        if rec["email_h"] is not None:
            opts.append(("email", rec["email_h"] / 24))
        if rec["call_days"] is not None:
            opts.append(("call", rec["call_days"] + 0.5))
        if rec["meet_days"] is not None:
            opts.append(("meeting", rec["meet_days"] + 0.5))
        if opts:
            rec["first"] = min(opts, key=lambda x: x[1])[0]
        rows.append(rec)
    comps = pd.DataFrame(rows)
    comps["client_name"] = comps.client.map(cl.client_name)
    comps["region"] = comps.client.map(tzs).map(region_of)
    comps["month"] = comps.sent.dt.strftime("%Y-%m")
    comps["sent"] = comps.sent.dt.strftime("%Y-%m-%d %H:%M")
    qa.append({"step": "Complaints dated before 2026 (quoted older mail; outside the period filter)",
               "rows": int((comps.month < "2026-01").sum())})
    qa.append({"step": "Complaints with an exact (time-zone corrected) email reply time", "rows": int(comps.email_exact.sum())})
    qa.append({"step": "Complaints with an approximate email reply time (next Cloudstaff message)",
               "rows": int((comps.email_h.notna() & ~comps.email_exact).sum())})
    qa.append({"step": "Complaints with no Cloudstaff email reply found in the thread", "rows": int(comps.email_h.isna().sum())})

    # ---- threads: useful + complaint threads
    th = cat[cat.worthwhile | cat.thread_id.isin(comp_threads)].copy()
    th["complaints"] = th.thread_id.map(y.groupby("thread_id").size()).fillna(0).astype(int)
    th["has_text"] = th.thread_id.isin(comp_threads)
    th["subject"] = th.subjects.str.split(" | ", regex=False).str[0].fillna("").str.slice(0, 150)
    th["first"] = pd.to_datetime(th["first"]).dt.strftime("%Y-%m-%d")
    th["last"] = pd.to_datetime(th["last"]).dt.strftime("%Y-%m-%d")
    threads = th[["thread_id", "client", "topic", "subject", "messages", "client_msgs", "cs_msgs", "first", "last",
                  "owner", "apologies", "median_reply_hours", "complaints", "has_text", "worthwhile"]].rename(
        columns={"thread_id": "th", "median_reply_hours": "med_h"})
    qa.append({"step": "Threads listed (useful or with a complaint)", "rows": len(threads)})

    # ---- replies (overall metrics), compact
    rr = resp[resp.plausible & resp.client.notna()].copy()
    rr["month"] = rr.client_sent_utc.dt.tz_convert(None).dt.strftime("%Y-%m")
    rr["after_complaint"] = rr.client_mkey.isin(y.mkey)
    topic_by_th = cat.set_index("thread_id").topic
    rr["topic"] = rr.thread_id.map(topic_by_th)
    rr["region"] = rr.client.map(tzs).map(region_of)
    rr = rr[rr.month >= "2026-01"]
    repliers = sorted(rr.replier.fillna("").unique())
    ridx = {r: i for i, r in enumerate(repliers)}
    replies = {"client": rr.client.tolist(), "month": rr.month.tolist(), "h": rr.hours.round(2).tolist(),
               "ac": rr.after_complaint.astype(int).tolist(), "r": rr.replier.fillna("").map(ridx).tolist(),
               "topic": rr.topic.fillna("other").tolist(), "repliers": repliers}
    qa.append({"step": "Timed Cloudstaff replies to client messages (2026, plausible)", "rows": len(rr)})

    # ---- clients: summary + monthly client-message counts and gaps between client messages
    cm = ms[ms.party.isin(["client", "client?"]) & ms.thread_client.notna()].copy()
    cm["d"] = pd.to_datetime(cm.sent).dt.normalize()
    cm = cm[cm.d >= "2026-01-01"]
    gaps = cm.drop_duplicates(["thread_client", "d"]).sort_values("d").groupby("thread_client").d.apply(
        lambda s: s.diff().dt.days.dropna())
    gap_med = gaps.groupby(level=0).median()
    months = pd.period_range("2026-01", pd.to_datetime(ms.sent).max().strftime("%Y-%m"), freq="M").strftime("%Y-%m").tolist()
    cm["month"] = cm.d.dt.strftime("%Y-%m")
    cmon = cm.groupby(["thread_client", "month"]).size().unstack(fill_value=0).reindex(columns=months, fill_value=0)
    csm = ms[ms.party.eq("cloudstaff") & ms.thread_client.notna()].copy()
    csm["month"] = pd.to_datetime(csm.sent).dt.strftime("%Y-%m")
    csmon = csm.groupby(["thread_client", "month"]).size().unstack(fill_value=0).reindex(columns=months, fill_value=0)
    keep = sorted(set(threads.client.dropna()) | comp_clients)
    crow = []
    for c in keep:
        crow.append({
            "client": c, "name": cl.client_name.get(c), "active": bool(cl.is_active.get(c, False)),
            "region": region_of(tzs.get(c)), "am": cl.account_manager_name.get(c),
            "gap_med_days": gap_med.get(c), "client_msgs_m": cmon.loc[c].tolist() if c in cmon.index else [0] * len(months),
            "cs_msgs_m": csmon.loc[c].tolist() if c in csmon.index else [0] * len(months),
            "meetings": int(((tl.client == c) & (tl.event == "meeting")).sum()),
            "calls": int(((tl.client == c) & (tl.event == "call")).sum()),
        })
    qa.append({"step": "Clients listed", "rows": len(crow)})

    meta = {"title": "Client Thread Explorer", "subtitle": "Complaints, responses and reply times from HubSpot email",
            "source": "HubSpot 2026 email, call, meeting and task tabs",
            "extract": pd.to_datetime(ms.sent).max().strftime("%Y-%m-%d"), "first_month": months[0],
            "last_month": months[-1], "months": months, "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "act_window_days": ACT_WINDOW_DAYS}
    out = {"meta": meta, "qa": qa, "complaints": records(comps), "threads": columns(threads), "messages": columns(msgs),
           "acts": records(acts), "replies": replies, "clients": records(pd.DataFrame(crow)),
           # the template's generic helpers expect D.rows; the explorer uses the named arrays above
           "rows": []}
    args.out.write_text(json.dumps(out, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB): complaints {len(comps):,}, threads {len(threads):,}, "
          f"messages {len(msgs):,}, acts {len(acts):,}, replies {len(rr):,}, clients {len(crow):,}")
    for q in qa:
        print(f"  {q['step']}: {q['rows']:,}")


if __name__ == "__main__":
    main()
