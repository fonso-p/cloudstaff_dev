"""Client timeline: email messages, meetings, tasks and calls per MyStaff client, in date order.

    python timeline.py build --signals <dir> --threads <dir> --other <dir> --out <dir>
    python timeline.py show  --out <dir> --client HARCOURTSMOVE [--from 2026-08-01 --to 2026-09-30]

Linking calls / meetings / tasks (HubSpot logs them with a date, an owner and a title only):
  jr       a JR-number in the title that appears in an email thread subject -> that thread and its client
  name     a client name / trading name / website label in the title (multi-word: phrase match;
           one word: only if the owner has emailed that client, see company_keys "When NOT to use a name key")
  person   "Call with X" / "Follow up with X" / "... w/ X": X matches an external email contact's name, and that
           contact has emailed with the same owner (or belongs to only one client)
An activity is attached to a thread when the JR or the person ties it to one (nearest thread of that contact
active within 14 days); otherwise it sits on the client timeline only.

Emails that mention a call ("thanks for taking my call", "as discussed on the phone") become
`call (mentioned)` events, flagged `logged_call_same_day` when a logged call exists for that client that day.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from cloudstaff_dev.common.company_keys import name_key  # noqa: E402
from clients import domain_map, load_clients, registrable  # noqa: E402

JR_RE = re.compile(r"\bJR-?\s?(\d{4,6})\b", re.I)
PERSON_RE = [
    ("call", re.compile(r"^\s*call with (.+?)\s*$", re.I)),
    ("task", re.compile(r"^\s*follow[ -]?up (?:with|on) (.+?)\s*$", re.I)),
    ("meeting", re.compile(r"\b(?:w/|with|-)\s*([A-Z][a-z]+(?: [A-Z][a-z'-]+){1,2})\s*(?:\(|$)")),
]
CALL_MENTION = re.compile(
    r"(?i)\b(thank(s| you) for (taking|your time on) (my|the|our) call|great (to chat|chatting|speaking)|"
    r"as discussed (on|over) the (phone|call)|(per|following|further to) our (call|phone call|conversation) "
    r"(today|earlier|yesterday|this morning|this afternoon)|(spoke|speaking|talked) (with|to) you (today|earlier|yesterday|just now)|"
    r"(tried|trying) to call you|missed your call|left (you )?a voicemail)\b"
)
GENERIC = {
    "cloudstaff", "staff", "solutions", "services", "group", "client", "clients", "global", "consulting", "partners",
    "meeting", "catch", "weekly", "monthly", "call", "interview", "online", "link", "support", "team", "digital",
    "health", "care", "capital", "property", "management", "marketing", "finance", "accounting", "legal",
    "recruitment", "onboarding", "review", "update", "project", "media", "systems", "technology", "technologies",
    "international", "enterprises", "holdings", "advisory", "real estate", "insurance", "logistics", "medical",
    "prime", "first", "united", "national", "premier", "elite", "smart", "first choice", "home", "homes", "hub",
}


def nk_person(s: str) -> str:
    s = re.sub(r"\(.*?\)", " ", str(s))
    s = re.sub(r"[^a-z ]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def build_name_index(clients: pd.DataFrame) -> tuple[dict, dict]:
    """phrase -> shortcodes (multi-word keys) and word -> shortcodes (one-word keys, need a 2nd check)."""
    multi, single = {}, {}
    c = clients.sort_values(["is_active", "staff"], ascending=False)
    for r in c.itertuples():
        keys = {name_key(r.client_name), name_key(r.trading_name) if isinstance(r.trading_name, str) else ""}
        if isinstance(r.dom, str) and r.dom:
            keys.add(r.dom.split(".")[0])  # website label, matched squashed
        for k in keys:
            k = k.strip()
            if len(squash(k)) < 4 or k in GENERIC:
                continue
            target = multi if " " in k else single
            target.setdefault(k if " " in k else squash(k), [])
            if r.shortcode not in target[k if " " in k else squash(k)]:
                target[k if " " in k else squash(k)].append(r.shortcode)
            if " " in k:  # also the squashed form for titles like HARCOURTSMOVE
                single.setdefault(squash(k), [])
                if r.shortcode not in single[squash(k)]:
                    single[squash(k)].append(r.shortcode)
    return multi, single


def match_title(title: str, owner: str, multi: dict, single: dict, owner_clients: dict) -> tuple[str | None, str | None]:
    if not isinstance(title, str) or not title.strip():
        return None, None
    t = " " + name_key(title) + " "
    best = None
    for k, codes in multi.items():
        if f" {k} " in t and (best is None or len(k) > len(best[0])):
            best = (k, codes)
    if best:
        codes = best[1]
        own = [c for c in codes if c in owner_clients.get(owner, set())]
        return (own or codes)[0], "name"
    toks = name_key(title).split()
    grams = {squash("".join(toks[i:j])) for i in range(len(toks)) for j in range(i + 1, min(i + 4, len(toks)) + 1)}
    for g in sorted(grams, key=len, reverse=True):
        if len(g) >= 5 and g in single:
            codes = single[g]
            own = [c for c in codes if c in owner_clients.get(owner, set())]
            if own:
                return own[0], "name"
            if len(g) >= 9 and len(codes) == 1:  # long distinctive squashed name (e.g. harcourtsmove)
                return codes[0], "name"
    return None, None


def build(args) -> None:
    ms = pd.read_parquet(args.signals / "message_signals.parquet")
    msgs = pd.read_parquet(args.threads / "messages.parquet", columns=["mkey", "thread_id", "to", "cc"])
    clients = load_clients()
    names = clients.drop_duplicates("shortcode").set_index("shortcode").client_name

    # ---- email events (client threads only)
    em = ms[ms.thread_client.notna() & ms.party.isin(["cloudstaff", "client", "client?", "cs_staff"])].copy()
    comp_path = args.signals.parent / "cmp" / "complaints.parquet"
    if comp_path.exists():
        comp = pd.read_parquet(comp_path)[["mkey", "is_complaint", "target", "severity", "churn_threat",
                                           "disengagement_notice"]]
        em = em.merge(comp.drop_duplicates("mkey"), on="mkey", how="left")
    em["event"] = "email " + em.party.str.replace("?", "", regex=False).map({"cloudstaff": "from Cloudstaff",
                                                                             "client": "from client",
                                                                             "cs_staff": "from Cloudstaff staff"})
    em["date"] = pd.to_datetime(em.sent).dt.normalize()
    em = em.rename(columns={"thread_client": "client", "Username": "owner", "from_email": "contact"})
    em["title"] = em.subject
    em["detail"] = em.own.str.slice(0, 300)
    em["link"] = "email"

    # owner -> clients they have emailed (second check for one-word names / person links)
    owner_clients = em.groupby("owner").client.agg(set).to_dict()

    # ---- contact directory: external person name -> (email, client), with the owners they wrote with
    ext = ms[ms.party.isin(["client", "client?"]) & ms.from_email.notna()].copy()
    ext["nk"] = ext.from_name.fillna("").map(nk_person)
    lp = ext.from_email.str.split("@").str[0].str.replace(r"[._-]+", " ", regex=True).map(nk_person)
    ext["nk"] = ext.nk.where(ext.nk.str.count(" ") >= 1, lp)
    ext = ext[ext.nk.str.count(" ") >= 1]
    contacts = ext.groupby("nk").agg(clients=("from_client", lambda s: set(s.dropna())),
                                     owners=("Username", lambda s: set(s.dropna())),
                                     emails=("from_email", lambda s: set(s.dropna())))
    contact_threads = ext.groupby(["nk"]).apply(lambda d: d[["thread_id", "sent"]].values.tolist()).to_dict()

    # JR number -> threads
    em_subj = ms.dropna(subset=["subject"])
    jr_rows = em_subj.assign(jr=em_subj.subject.str.extract(JR_RE, expand=False)).dropna(subset=["jr"])
    jr_thread = jr_rows.groupby("jr").agg(thread_id=("thread_id", lambda s: s.mode().iat[0]),
                                          client=("thread_client", lambda s: s.dropna().mode().iat[0] if s.notna().any() else None))

    multi, single = build_name_index(clients)

    # ---- activities
    acts = []
    for kind, col, extra in (("call", "call_title", None), ("task", "task_subject", None),
                             ("meeting", "meeting_title", "hs_meeting_summary")):
        d = pd.read_parquet(args.other / f"{kind}.parquet")
        d = d.rename(columns={col: "title", "Username": "owner"})
        d["detail"] = d[extra].fillna("").str.replace(r"<[^>]+>", " ", regex=True).str.slice(0, 600) if extra else ""
        d["event"] = kind
        d["date"] = pd.to_datetime(d.timestamp).dt.normalize()
        acts.append(d[["row", "date", "owner", "event", "title", "detail"]].assign(src_row=lambda x: x.row))
    acts = pd.concat(acts, ignore_index=True)
    acts["client"] = None
    acts["thread_id"] = pd.NA
    acts["link"] = None
    acts["contact"] = None

    # 1. JR
    jr = acts.title.str.extract(JR_RE, expand=False)
    hit = jr.isin(jr_thread.index)
    acts.loc[hit, "thread_id"] = jr[hit].map(jr_thread.thread_id)
    acts.loc[hit, "client"] = jr[hit].map(jr_thread.client)
    acts.loc[hit, "link"] = "jr"
    # 2. person
    for i, r in acts[acts.client.isna()].iterrows():
        rx = dict(PERSON_RE)[r.event]
        m = rx.search(r.title) if isinstance(r.title, str) else None
        if not m:
            continue
        nk = nk_person(m.group(1))
        if nk not in contacts.index:
            continue
        info = contacts.loc[nk]
        cl = info.clients
        if r.owner in info.owners and len(cl) >= 1:
            pick = sorted(cl)[0] if len(cl) == 1 else next((c for c in cl if c in owner_clients.get(r.owner, set())), None)
        elif len(cl) == 1:
            pick = next(iter(cl))
        else:
            pick = None
        if pick is None:
            continue
        acts.at[i, "client"] = pick
        acts.at[i, "link"] = "person"
        acts.at[i, "contact"] = ";".join(sorted(info.emails))
        near = [(t, s) for t, s in contact_threads.get(nk, []) if pd.notna(s) and abs((pd.Timestamp(s) - r.date).days) <= 14]
        if near:
            acts.at[i, "thread_id"] = min(near, key=lambda x: abs((pd.Timestamp(x[1]) - r.date).days))[0]
    # 3. client name in title
    for i, r in acts[acts.client.isna()].iterrows():
        code, how = match_title(r.title, r.owner, multi, single, owner_clients)
        if code:
            acts.at[i, "client"] = code
            acts.at[i, "link"] = how

    # ---- call mentions inside emails
    mention = em[em.own.fillna("").str.contains(CALL_MENTION)].copy()
    mention["event"] = "call (mentioned in email)"
    mention["title"] = mention.own.map(lambda s: CALL_MENTION.search(s).group(0))
    logged = acts[acts.event.eq("call") & acts.client.notna()][["client", "date"]].drop_duplicates()
    logged["logged_call_same_day"] = True
    mention = mention.merge(logged, on=["client", "date"], how="left")
    mention["logged_call_same_day"] = mention.logged_call_same_day.fillna(False).astype(bool)

    cols = ["client", "date", "sent", "event", "owner", "contact", "thread_id", "title", "detail", "link", "apology",
            "complaint_kw", "is_complaint", "target", "severity", "churn_threat", "disengagement_notice",
            "logged_call_same_day", "mkey", "src_row"]
    em["sent_time"] = pd.to_datetime(em.sent)
    tl = pd.concat([
        em.assign(sent=em.sent_time.where(~em.sent_is_date_only)),
        mention.assign(sent=pd.NaT),
        acts[acts.client.notna()].assign(sent=pd.NaT),
    ], ignore_index=True)
    for c in cols:
        if c not in tl:
            tl[c] = None
    tl = tl[cols]
    tl["client_name"] = tl.client.map(names)
    tl["thread_id"] = pd.to_numeric(tl.thread_id, errors="coerce").astype("Int64")
    order = {"meeting": 0, "call": 1, "task": 2, "call (mentioned in email)": 3}
    tl["_o"] = tl.event.map(order).fillna(4)
    tl = tl.sort_values(["client", "date", "sent", "_o"]).drop(columns="_o").reset_index(drop=True)
    args.out.mkdir(parents=True, exist_ok=True)
    tl.to_parquet(args.out / "client_timeline.parquet", compression="zstd")
    acts.to_parquet(args.out / "activities_linked.parquet")

    a = acts
    print("activities linked to a client:")
    print(a.groupby("event").apply(lambda d: pd.Series({
        "rows": len(d), "linked": d.client.notna().mean(), "to_thread": d.thread_id.notna().mean(),
        **{f"by_{k}": (d.link == k).mean() for k in ("jr", "person", "name")}})).round(3).to_string())
    print(f"call mentions in client emails: {len(mention):,} (logged call same day: {mention.logged_call_same_day.mean():.0%})")
    print(f"timeline: {len(tl):,} events, {tl.client.nunique():,} clients")


def show(args) -> None:
    tl = pd.read_parquet(args.out / "client_timeline.parquet")
    t = tl[tl.client.eq(args.client)]
    if args.date_from:
        t = t[t.date >= args.date_from]
    if args.date_to:
        t = t[t.date <= args.date_to]
    print(f"{args.client} — {t.client_name.dropna().iat[0] if t.client_name.notna().any() else ''}: {len(t)} events\n")
    for r in t.itertuples():
        when = f"{r.sent:%Y-%m-%d %H:%M}" if pd.notna(r.sent) else f"{r.date:%Y-%m-%d}      "
        flags = []
        if r.is_complaint is True:
            flags.append(f"COMPLAINT:{r.target}/{r.severity}")
        if isinstance(r.apology, str):
            flags.append(f"apology:{r.apology}")
        if r.churn_threat is True:
            flags.append("CHURN THREAT")
        if r.event == "call (mentioned in email)" and not r.logged_call_same_day:
            flags.append("not logged")
        th = f"[t{r.thread_id}]" if pd.notna(r.thread_id) else ""
        title = str(r.title or "")[:90]
        print(f"{when} {r.event:<26} {str(r.owner or ''):<10} {th:<9} {title} {' '.join(flags)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    for a in ("signals", "threads", "other", "out"):
        p.add_argument(f"--{a}", type=Path, required=True)
    p = sub.add_parser("show")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--client", required=True)
    p.add_argument("--from", dest="date_from")
    p.add_argument("--to", dest="date_to")
    args = ap.parse_args()
    {"build": build, "show": show}[args.cmd](args)


if __name__ == "__main__":
    main()
