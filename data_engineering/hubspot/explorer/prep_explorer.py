"""Build the JSON for the Client Thread Explorer (explorer_template.html).

    python prep_explorer.py --work <pipeline dir with signals/ timeline/ catalog/ threads/> --out explorer.json
                            [--cmp <dir with complaints.parquet>] [--labels <full_run dir>] [--scrub]

--labels embeds the thread labels from the full LLM run (<full_run>/out/bNNN.jsonl, read directly so the
page always shows every batch labelled so far) plus the rule-based churn risk. Labelled threads also get
their messages embedded (TEXT_LABELLED characters each), so the Thread view can show the conversation and
its labels side by side.

--scrub writes the SCRUBBED view: every message text, subject, sender, quote, call/meeting note and
Cloudstaff person name goes through scrub.py (the same rules and placeholders as the LLM labelling run),
client names are dropped (the page shows the shortcode), and a leak check must find no email, link or phone
left. Placeholders map back to people only through the local people mapping, which is never embedded.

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
import base64
import datetime as dt
import gzip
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
TEXT_LABELLED = 600   # messages of threads with LLM labels (--labels), so evidence quotes are mostly visible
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


LABEL_KEYS = ["topic", "subtopic", "topic_2", "suggested_topic", "stage", "outcome", "signals", "evidence",
              "staff_involved", "reduce_reason", "client_sentiment", "nature", "summary", "confidence"]


def load_labels(run: Path) -> pd.DataFrame:
    """Every valid label line in <run>/out/bNNN.jsonl, one row per thread, with the rule-based churn risk."""
    from thread_sample import churn_risk
    rows = []
    for p in sorted((run / "out").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            r = {"th": int(d["th"]), "batch": p.stem, **{k: d.get(k) for k in LABEL_KEYS}}
            r["churn_risk"] = churn_risk(d.get("signals") or [], d.get("client_sentiment"), d.get("subtopic"), d.get("stage"))
            rows.append(r)
    return pd.DataFrame(rows).drop_duplicates("th", keep="last")


def scrub_view(out: dict, W: Path) -> dict:
    """Replace personal data in the explorer payload with scrub.py placeholders (in place) and leak-check it."""
    from scrub import EMAIL, PHONE, TEL_LINK, URL, _phone_ok, build_scrubber
    sc = build_scrubber(W / "threads", W / "signals")
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet", columns=["thread_id", "client"])
    th_client = dict(zip(cat.thread_id, cat.client))
    users: dict = {}

    # last pass: exact MyStaff client / trading names (scrub.py matches normalised name keys, which misses
    # some written forms such as "K8 Solutions" after a sender's name); the page shows clients by shortcode
    cl_all = load_clients()
    cnames = sorted({n.strip() for n in pd.concat([cl_all.client_name, cl_all.trading_name]).dropna()
                     if len(n.strip()) >= 6 and "cloudstaff" not in n.lower()}, key=len, reverse=True)
    CO = re.compile(r"(?<![\w<])(" + "|".join(map(re.escape, cnames)) + r")(?![\w>])", re.I) if cnames else None

    def s(t, th=None, client=None):
        if not isinstance(t, str) or not t:
            return t
        t = sc.scrub_text(t, th, client)
        return CO.sub("<COMPANY>", t) if CO else t

    def user(u):
        """HubSpot owner username / Cloudstaff address -> the person's placeholder, else a stable CS_USER tag."""
        if not isinstance(u, str) or not u:
            return u
        key = u.lower() if "@" in u else f"{u.lower()}@cloudstaff.com"
        if key in sc.person_id:
            return sc.person_id[key]
        return users.setdefault(u.lower(), f"<CS_USER_{len(users) + 1}>")

    for M in (out["messages"], out.get("lab_messages")):
        if not M:
            continue
        for i, th in enumerate(M["th"]):
            c = th_client.get(th)
            for k in ("who", "email", "subj", "text", "evidence"):
                M[k][i] = s(M[k][i], th, c)
    for r in out["complaints"]:
        r["evidence"], r["subj"] = s(r["evidence"], r["th"], r["client"]), s(r["subj"], r["th"], r["client"])
        r["replier"], r["client_name"] = user(r["replier"]), None
    T = out["threads"]
    T["subject"] = [s(x, th, c) for x, th, c in zip(T["subject"], T["th"], T["client"])]
    T["owner"] = [user(x) for x in T["owner"]]
    for a in out["acts"]:
        a["owner"], a["title"], a["detail"] = user(a["owner"]), s(a["title"], None, a["client"]), s(a["detail"], None, a["client"])
    out["replies"]["repliers"] = [user(x) for x in out["replies"]["repliers"]]
    for c in out["clients"]:
        c["name"], c["am"] = None, s(c["am"])
    if out.get("labels"):
        L = out["labels"]
        for i, th in enumerate(L["th"]):
            c = th_client.get(th)
            L["summary"][i] = s(L["summary"][i], th, c)
            L["suggested_topic"][i] = s(L["suggested_topic"][i], th, c)
            L["evidence"][i] = {k: s(v, th, c) for k, v in (L["evidence"][i] or {}).items()}
            L["staff_involved"][i] = [s(v, th, c) for v in (L["staff_involved"][i] or [])]

    # leak check over every string in the payload: no email, link or phone may survive
    texts, where = [], []
    def walk(v, path):
        if isinstance(v, str):
            texts.append(v)
            where.append(path)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{path}.{k}")
        elif isinstance(v, list):
            for x in v:
                walk(x, path)
    walk({k: v for k, v in out.items() if k not in ("meta", "qa")}, "")
    # client keys are MyStaff shortcodes; some are 11-digit numbers (ABN-like) that look like phones
    keep = [not w.endswith(".client") for w in where]
    texts = [t for t, k in zip(texts, keep) if k]
    where = [w for w, k in zip(where, keep) if k]
    hits = [(w, m.group(0)) for t, w in zip(texts, where) for m in PHONE.finditer(t) if _phone_ok(m)]
    for w, h in hits[:15]:
        print(f"  phone-like left in {w}: {h!r}")
    left = {"emails": sum(len(EMAIL.findall(t)) for t in texts), "urls": sum(len(URL.findall(t)) for t in texts),
            "phones": sum(sum(1 for m in PHONE.finditer(t) if _phone_ok(m)) + len(TEL_LINK.findall(t)) for t in texts)}
    blob = "\n".join(texts)
    found = [n for n in cnames if re.search(r"(?<![\w<])" + re.escape(n) + r"(?![\w>])", blob, re.I)]
    for n in found[:10]:
        f = next((w for t, w in zip(texts, where) if re.search(r"(?<![\w<])" + re.escape(n) + r"(?![\w>])", t, re.I)), "?")
        print(f"  client name left: {n!r} in {f}")
    left["client_names"] = len(found)
    print(f"scrubbed view: {len(texts):,} strings; left after scrubbing: {left}; scrubber stats {dict(sc.stats)}")
    if any(left.values()):
        sys.exit("leak check failed: personal data left in the scrubbed view; not writing it")
    out["qa"].append({"step": "Scrubbed view: emails / links / phones left after scrubbing", "rows": 0})
    out["meta"].update(scrubbed=True, title="Client Thread Explorer (scrubbed)",
                       subtitle="Scrubbed view: people, addresses and phone numbers replaced by placeholders; clients shown by shortcode")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cmp", type=Path, help="folder with complaints.parquet (default <work>/cmp)")
    ap.add_argument("--labels", type=Path, help="full LLM run folder (with out/bNNN.jsonl) to embed thread labels")
    ap.add_argument("--scrub", action="store_true", help="write the scrubbed view")
    args = ap.parse_args()
    W = args.work
    labels = load_labels(args.labels) if args.labels else pd.DataFrame(columns=["th", "batch", *LABEL_KEYS, "churn_risk"])
    lab_threads = set(labels.th)

    clients = load_clients()
    tzs = client_tz(clients)
    cl = clients.drop_duplicates("shortcode").set_index("shortcode")
    ms = pd.read_parquet(W / "signals" / "message_signals.parquet")
    cp = pd.read_parquet((args.cmp or W / "cmp") / "complaints.parquet")
    if "raised_by" not in cp:
        cp["raised_by"] = "client"
    resp = pd.read_parquet(W / "signals" / "responses.parquet")
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet")
    tl = pd.read_parquet(W / "timeline" / "client_timeline.parquet")
    qa = []

    y = cp[cp.is_complaint == True].copy()  # noqa: E712
    y["sent"] = pd.to_datetime(y.sent)
    comp_threads = set(y.thread_id)
    comp_clients = set(y.thread_client.dropna())
    qa += [{"step": "Keyword complaint candidates (client and staff messages)", "rows": len(cp)},
           {"step": "Confirmed complaints (LLM)", "rows": len(y)},
           {"step": "  of which raised by Cloudstaff staff writing from a client address", "rows": int((y.raised_by == "staff").sum())},
           {"step": "Threads with a confirmed complaint", "rows": len(comp_threads)},
           {"step": "Clients with a confirmed complaint", "rows": len(comp_clients)}]

    # ---- messages of complaint threads (and labelled threads); date-only messages sort at the end of their day
    m = ms[ms.thread_id.isin(comp_threads | lab_threads)].copy()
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
    lim = np.where(m.complaint.notna(), TEXT_COMPLAINT, np.where(m.mkey.isin(first_reply_to_complaint), TEXT_REPLY,
                   np.where(m.thread_id.isin(lab_threads), TEXT_LABELLED, TEXT_DEFAULT)))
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
    qa.append({"step": "Messages in complaint and labelled threads (embedded with text)", "rows": len(msgs)})
    if len(labels):
        qa.append({"step": "Threads with LLM labels (full run, batches done so far)", "rows": len(labels)})
        qa.append({"step": "  of which found in the thread catalog", "rows": int(labels.th.isin(set(cat.thread_id)).sum())})
        qa.append({"step": "  of which with messages embedded", "rows": int(labels.th.isin(set(msgs.th)).sum())})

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
               "raised_by": r.raised_by,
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
    th = cat[cat.worthwhile | cat.thread_id.isin(comp_threads | lab_threads)].copy()
    th["complaints"] = th.thread_id.map(y.groupby("thread_id").size()).fillna(0).astype(int)
    th["has_text"] = th.thread_id.isin(set(msgs.th))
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
    lab_only = msgs.th.isin(lab_threads - comp_threads)
    out = {"meta": meta, "qa": qa, "complaints": records(comps), "threads": columns(threads), "messages": columns(msgs[~lab_only]),
           "lab_messages": columns(msgs[lab_only]) if lab_only.any() else None,
           "acts": records(acts), "replies": replies, "clients": records(pd.DataFrame(crow)),
           "labels": columns(labels) if len(labels) else None,
           # the template's generic helpers expect D.rows; the explorer uses the named arrays above
           "rows": []}
    meta["scrubbed"] = False
    if args.scrub:
        out = scrub_view(out, W)
    # messages of labelled threads without a complaint: gzip + base64, unpacked in the browser on load
    # (DecompressionStream), which keeps the page about a third of the size
    lm = out.pop("lab_messages", None)
    out["lab_messages_gz"] = None
    if lm:
        raw = json.dumps(lm, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        out["lab_messages_gz"] = base64.b64encode(gzip.compress(raw, 9)).decode("ascii")
        print(f"labelled-thread messages: {len(lm['th']):,} messages, {len(raw) / 1e6:.1f} MB -> "
              f"{len(out['lab_messages_gz']) / 1e6:.1f} MB gzip+base64")
    args.out.write_text(json.dumps(out, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB): complaints {len(comps):,}, threads {len(threads):,}, "
          f"messages {len(msgs):,}, acts {len(acts):,}, replies {len(rr):,}, clients {len(crow):,}")
    for q in qa:
        print(f"  {q['step']}: {q['rows']:,}")


if __name__ == "__main__":
    main()
