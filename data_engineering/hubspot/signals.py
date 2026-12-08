"""Client signals from rebuilt email threads: client per thread, response times, apologies,
and complaint candidates (keyword net, to be confirmed by an LLM pass).

Inputs: the --threads dir from threads.py (messages.parquet, copies.parquet) and the MyStaff
client list (Data superset/MS_Client_details.csv, via clients.py).

    python data_engineering/hubspot/signals.py --threads <dir> --out-dir <dir>

Writes to --out-dir:
  message_signals.parquet  one row per unique message: client, side, apology type, complaint-candidate flag
  responses.parquet        one row per client message that Cloudstaff replied to directly, with hours to reply
  thread_summary.parquet   one row per thread: client, counts, first/last date, response stats, flags

Time zones: a quoted header time is in the zone of whoever's mail client quoted it (the author of
the message above it in the same logged email). Cloudstaff senders are taken as Asia/Manila; clients
use the MyStaff timezone (US clients by office state). Pairs whose quoter zone is unknown are skipped.

Offshore staff often write from the address the client gave them. Those senders (StaffCentral
`Customer Issued Email`, checked as in scrub.py, or a roster handle in the display name) get party
"cs_staff": they are not the client, so they are left out of reply pairs (on both sides) and the complaint
net, and their quoted times are read as Manila time. --no-roster restores the old behaviour.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import CLOUDSTAFF, FREEMAIL, domain_map, load_clients, registrable  # noqa: E402

CS_TZ = "Asia/Manila"
TZ_MAP = {
    "Australia - New South Wales": "Australia/Sydney", "Global - New South Wales": "Australia/Sydney",
    "Australia - Victoria": "Australia/Melbourne", "Global - Victoria": "Australia/Melbourne",
    "Australia - Queensland": "Australia/Brisbane", "Australia - Western Australia": "Australia/Perth",
    "Australia - South Australia": "Australia/Adelaide", "Australia - Australian Capital Territory": "Australia/Sydney",
    "Australia - Tasmania": "Australia/Hobart", "Australia - Northern Territory": "Australia/Darwin",
    "Australia": "Australia/Sydney", "PH-QLD NEXON": "Australia/Brisbane",
    "Philippines": "Asia/Manila", "PH-CREDIT WIPFLI": "America/Chicago",
    "United Kingdom": "Europe/London", "Global - United Kingdom": "Europe/London",
    "New Zealand": "Pacific/Auckland", "Global - New Zealand": "Pacific/Auckland",
    "Canada": "America/Toronto", "Singapore": "Asia/Singapore", "Hongkong": "Asia/Hong_Kong",
    "Sweden": "Europe/Stockholm", "Norway": "Europe/Oslo", "China": "Asia/Shanghai",
    "Global - Sri Lanka": "Asia/Colombo", "Global - India": "Asia/Kolkata", "United States - India": "Asia/Kolkata",
    "USA New Jersey": "America/New_York",
}
US_STATE_TZ = {
    "America/Los_Angeles": ["california", "ca", "washington", "wa", "oregon", "or", "nevada", "nv"],
    "America/Denver": ["colorado", "co", "utah", "ut", "new mexico", "nm", "montana", "idaho", "wyoming"],
    "America/Phoenix": ["arizona", "az"],
    "America/Chicago": ["texas", "tx", "illinois", "il", "minnesota", "mn", "wisconsin", "wi", "missouri", "mo",
                        "iowa", "ia", "oklahoma", "ok", "kansas", "ks", "nebraska", "louisiana", "la", "alabama",
                        "al", "mississippi", "arkansas", "tennessee", "tn"],
}
US_DEFAULT_TZ = "America/New_York"

SIG_CUT = re.compile(
    r"(?im)^\s*(--\s*$|best regards|kind regards|warm(est)? regards|regards,?\s*$|cheers,?\s*$|thanks,?\s*$|"
    r"thank you,?\s*$|many thanks|sent from my|get outlook for|this (e-?mail|message) (and any attachments )?(is|may be) confidential)"
)
APOLOGY_TYPES = [
    ("delay", r"(sorry|apologi[sz]e|apologies)\b[^.\n]{0,40}\b(late|delay(ed)?|slow|wait(ing)?)\b"
              r"|(sorry|apologies) for (only now|just now|getting back)"),
    ("error", r"(sorry|apologi[sz]e|apologies)\b[^.\n]{0,40}\b(error|mistake|oversight|miss(ed)?|wrong|incorrect|confusion|mix-?up)\b"),
    ("inconvenience", r"(sorry|apologi[sz]e|apologies)\b[^.\n]{0,40}\b(inconvenience|trouble|frustration|disruption|issue|issues)\b"),
    ("empathy", r"\bsorry to hear\b|\bso sorry (about|for) your\b"),
    ("politeness", r"(sorry|apologies) (to|for) (bother|chase|chasing|the (short notice|back and forth|follow[- ]?up))"
                   r"|sorry for the (multiple|double|duplicate) (emails?|messages?)"),
    ("other", r"\b(apologi[sz]e|apologies|sorry|regret (to|that))\b"),
]
APOLOGY_RES = [(k, re.compile(p, re.I)) for k, p in APOLOGY_TYPES]
COMPLAINT_NET = re.compile(
    r"(?i)\b(disappoint\w*|frustrat\w*|unhappy|not (happy|satisfied|acceptable|good enough|working( out)?)|"
    r"unacceptable|dissatisf\w*|complain\w*|escalat\w*|concern(s|ed)? (about|with|regarding|over)|"
    r"poor (performance|quality|service|communication|attendance)|(still|again) (not|no|waiting)|"
    r"(no|lack of) (response|reply|update|communication)|chas(e|ing) (this|you|again|up)|"
    r"reconsider|terminat\w*|cancel\w*|end (the|our|this) (contract|engagement|agreement)|"
    r"(refund|credit note|discount) (for|on)|why (was|were|is|has|have|did|didn't|wasn't|hasn't)|"
    r"(very|extremely|really|quite) (upset|annoyed|concerned)|let down|not (been )?(resolved|fixed|addressed)|"
    r"(serious|major|ongoing|recurring|repeated) (issue|problem|concern)s?)\b"
)
SYSTEM_SENDER = re.compile(r"(?i)^(no-?reply|noreply|do-?not-?reply|notifications?|mailer-daemon|postmaster|alerts?)@")


def own_text(text: str) -> str:
    """The message's own words: URLs and quote marks out, cut at the sign-off/signature."""
    t = re.sub(r"<?https?://\S+>?|\[cid:[^\]]*\]|mailto:\S+", " ", text or "")
    t = re.sub(r"(?m)^[\s>]+", "", t)
    m = SIG_CUT.search(t)
    if m and m.start() > 20:
        t = t[: m.start()]
    return re.sub(r"[ \t]+", " ", t).strip()


def apology_type(t: str) -> str | None:
    for k, rx in APOLOGY_RES:
        if rx.search(t):
            return k
    return None


def client_tz(c: pd.DataFrame) -> pd.Series:
    def one(r):
        tz = r.timezone if isinstance(r.timezone, str) else ""
        if "United States" in tz or tz.startswith("USA"):
            st = str(r.office_address_state or "").strip().lower()
            for zone, states in US_STATE_TZ.items():
                if st in states:
                    return zone
            return US_DEFAULT_TZ
        return TZ_MAP.get(tz)
    s = pd.Series([one(r) for r in c.itertuples()], index=c.shortcode)
    return s[~s.index.duplicated()]


def message_utc(work: Path) -> pd.DataFrame:
    """One UTC time per message (mkey), from the pipeline's saved files.

    A quoted header's time is in the zone of whoever quoted it (the sender of the message above it in the
    logged email), with no offset written. Each quoter's offset is learned from the data: messages quoted
    both by a client contact (zone from MyStaff) and by the quoter give local minus UTC; the quoter's
    usual offset (half-hour steps, 3+ messages, 60%+ agreement) is used. A US-based account manager is then
    on US time, not Manila. Quoters with no learned offset fall back to the old rule (Cloudstaff
    and staff: Manila; client: MyStaff zone) and, if none applies, the thread client's zone or Manila; those
    times are `approx`. Messages with a date only get no UTC time.
    Returns mkey -> utc, approx (the median over the message's copies; learned/exact copies win)."""
    ms = pd.read_parquet(work / "signals" / "message_signals.parquet", columns=["mkey", "party", "thread_client"])
    cp = pd.read_parquet(work / "threads" / "copies.parquet",
                         columns=["row", "pos", "mkey", "from_email", "sent", "sent_is_date_only"])
    party = ms.drop_duplicates("mkey").set_index("mkey").party
    client = ms.drop_duplicates("mkey").set_index("mkey").thread_client
    tz_by_client = client_tz(load_clients())
    cp = cp.sort_values(["row", "pos"])
    above = cp.groupby("row").shift(1)
    cp["quoter"] = above.mkey.map(party)
    cp["quoter_email"] = above.from_email.str.lower()
    # a Cloudstaff quoter with no address on record: the HubSpot user who logged the email (the newest
    # message's sender in 97% of logged emails where that sender is a known Cloudstaff address)
    logger = pd.read_parquet(work / "threads" / "messages.parquet", columns=["row", "Username"]) \
        .dropna().drop_duplicates("row").set_index("row").Username.str.lower() + "@cloudstaff.com"
    gap = cp.quoter_email.isna() & cp.quoter.eq("cloudstaff")
    cp.loc[gap, "quoter_email"] = cp.row[gap].map(logger)
    ok = cp.pos.gt(0) & cp.sent.notna() & ~cp.sent_is_date_only.fillna(False).astype(bool)
    cp = cp[ok].copy()
    ctz = cp.mkey.map(client).map(tz_by_client)

    # 1. reference times: copies quoted by a client contact whose client zone is known
    ref = cp[cp.quoter.isin(["client", "client?"]) & ctz.notna()].copy()
    ref["utc"] = to_utc(ref.sent, ctz[ref.index]).dt.tz_localize(None)
    ref_utc = ref.dropna(subset=["utc"]).groupby("mkey").utc.median()
    # 2. each quoter's usual offset (local - UTC), from messages that also have a reference time
    o = cp[cp.quoter_email.notna() & cp.mkey.isin(ref_utc.index)]
    off = ((o.sent - o.mkey.map(ref_utc)).dt.total_seconds() / 1800).round() / 2     # hours, half-hour steps
    off = off[off.abs() <= 14]
    learned = {}
    for q, s in off.groupby(o.quoter_email[off.index]):
        vc = s.value_counts()
        if len(s) >= 3 and vc.iat[0] / len(s) >= 0.6:
            learned[q] = vc.index[0]
    # 3. UTC per copy: learned offset, else the old rule, else a guess
    lo = cp.quoter_email.map(learned)
    cp["utc"] = pd.NaT
    has = lo.notna()
    cp.loc[has, "utc"] = cp.sent[has] - pd.to_timedelta(lo[has], unit="h")
    cp["approx"] = ~has
    rule = np.where(cp.quoter.isin(["cloudstaff", "cs_staff"]), CS_TZ,
                    np.where(cp.quoter.isin(["client", "client?"]), ctz, None))
    rule = pd.Series(rule, index=cp.index).where(lambda s: s.notna(), ctz.fillna(CS_TZ))
    rest = ~has
    cp.loc[rest, "utc"] = to_utc(cp.sent[rest], rule[rest]).dt.tz_localize(None).values
    # a client quoter in a known zone is as good as a learned offset
    cp.loc[rest & cp.quoter.isin(["client", "client?"]) & ctz.notna(), "approx"] = False
    cp = cp[cp.utc.notna()]
    best = cp.groupby("mkey").approx.transform("min")
    cp = cp[cp.approx == best]
    out = cp.groupby("mkey").agg(utc=("utc", "median"), approx=("approx", "first"))
    out.attrs["learned"] = len(learned)
    return out


def to_utc(local: pd.Series, zones: pd.Series) -> pd.Series:
    out = pd.Series(pd.NaT, index=local.index, dtype="datetime64[ns, UTC]")
    for z, idx in zones.dropna().groupby(zones.dropna()).groups.items():
        loc = pd.to_datetime(local.loc[idx])
        out.loc[idx] = loc.dt.tz_localize(z, ambiguous="NaT", nonexistent="shift_forward").dt.tz_convert("UTC")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--no-roster", action="store_true", help="do not mark staff writing from client addresses")
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    msgs = pd.read_parquet(args.threads / "messages.parquet")
    copies = pd.read_parquet(args.threads / "copies.parquet")
    clients = load_clients()
    tz_by_client = client_tz(clients)

    # ---- client per message and per thread
    def dom(e):
        return e.split("@")[-1].lower() if isinstance(e, str) and "@" in e else None

    msgs["from_dom"] = msgs.from_email.map(dom)
    all_doms = pd.concat([
        msgs.from_dom,
        msgs.to.fillna("").str.split(";").explode().map(dom),
        msgs.cc.fillna("").str.split(";").explode().map(dom),
    ]).dropna().unique()
    dmap = domain_map(pd.Series(all_doms), clients).set_index("email_domain")
    msgs["from_client"] = msgs.from_dom.map(dmap.shortcode)
    msgs["from_match"] = msgs.from_dom.map(dmap.match)
    # thread client: most frequent client among senders, else among recipients
    rec = msgs[["thread_id", "to", "cc"]].assign(addr=lambda d: (d.to.fillna("") + ";" + d.cc.fillna("")).str.split(";"))
    rec = rec.explode("addr")
    rec["client"] = rec.addr.map(dom).map(dmap.shortcode)
    sender_mode = msgs.dropna(subset=["from_client"]).groupby("thread_id").from_client.agg(lambda s: s.mode().iat[0])
    recip_mode = rec.dropna(subset=["client"]).groupby("thread_id").client.agg(lambda s: s.mode().iat[0])
    thread_client = sender_mode.combine_first(recip_mode)
    msgs["thread_client"] = msgs.thread_id.map(thread_client)

    reg = msgs.from_dom.map(registrable, na_action="ignore")
    msgs["party"] = np.select(
        [msgs.side.eq("cloudstaff"), msgs.from_client.notna(), reg.isin(FREEMAIL),
         msgs.from_email.fillna("").str.match(SYSTEM_SENDER.pattern), msgs.side.str.startswith("external")],
        ["cloudstaff", "client", "freemail", "system", "other_external"], default="unknown",
    )
    # newest messages with no header: an external reply in a client thread counts as the client
    guess = msgs.party.eq("unknown") & msgs.side.eq("external?") & msgs.thread_client.notna()
    msgs.loc[guess, "party"] = "client?"
    # offshore staff writing from a client-issued address
    if not args.no_roster:
        from scrub import client_issued_staff, load_roster, HANDLE
        staff, _ = client_issued_staff(load_roster(cache=args.threads.parent / "staff_roster.parquet"))
        emails = set(staff.customer_email)
        # only handles shaped like Cloudstaff usernames (nickname + surname initials: AnnaF, JazzyB), so a
        # client called "(Bob)" in a display name is not taken for staff
        u = staff.username.dropna()
        handles = set(u[u.str.fullmatch(r"[A-Z]?[a-z]{2,}[A-Z]{1,2}")].str.lower())
        handle = msgs.from_name.fillna("").str.extract(HANDLE.pattern, expand=False).str.lower()
        is_staff = msgs.party.isin(["client", "client?", "other_external", "freemail", "unknown"]) & (
            msgs.from_email.fillna("").str.lower().isin(emails) | handle.isin(handles))
        msgs.loc[is_staff, "party"] = "cs_staff"
        print(f"cs_staff: {int(is_staff.sum()):,} messages from {msgs.from_email[is_staff].str.lower().nunique():,} addresses")

    # ---- apologies and complaint candidates (own words only)
    msgs["own"] = msgs.text.map(own_text)
    # Cloudstaff emails pasted or forwarded inside a non-Cloudstaff sender's message are not their words
    from pasted import drop_pasted
    other = ~msgs.party.isin(["cloudstaff", "cs_staff"]) & msgs.text.str.contains("cloudstaff.com", case=False, na=False)
    msgs.loc[other, "own"] = msgs.loc[other, "text"].map(lambda t: own_text(drop_pasted(t)))
    cs = msgs.party.eq("cloudstaff") & ~msgs.template
    msgs["apology"] = None
    msgs.loc[cs, "apology"] = msgs.loc[cs, "own"].map(apology_type)
    # client messages, plus staff writing from client addresses: their concerns are kept and told apart
    # downstream by party (complaints.py raised_by)
    cl = msgs.party.isin(["client", "client?", "cs_staff"]) & ~msgs.template
    msgs["complaint_kw"] = False
    msgs.loc[cl, "complaint_kw"] = msgs.loc[cl, "own"].str.contains(COMPLAINT_NET)
    msgs["complaint_hit"] = None
    hits = msgs.complaint_kw
    msgs.loc[hits, "complaint_hit"] = msgs.loc[hits, "own"].map(lambda s: COMPLAINT_NET.search(s).group(0).lower())

    # ---- response times from reply pairs inside each logged email
    party_by_key = msgs.drop_duplicates("mkey").set_index("mkey").party
    client_by_key = msgs.drop_duplicates("mkey").set_index("mkey").thread_client
    cp = copies.sort_values(["row", "pos"]).copy()
    cp["party"] = cp.mkey.map(party_by_key)
    cp["client"] = cp.mkey.map(client_by_key)
    prev = cp.groupby("row").shift(1)  # the message above = whoever quoted this one
    cp["quoter_party"] = prev.party
    cp["quoter_tz"] = np.where(prev.party.isin(["cloudstaff", "cs_staff"]), CS_TZ,
                               np.where(prev.party.isin(["client", "client?"]), cp.client.map(tz_by_client), None))
    has_header = cp.pos.gt(0)
    cp["sent_utc"] = pd.NaT
    ok = has_header & cp.quoter_tz.notna() & cp.sent.notna()
    cp.loc[ok, "sent_utc"] = to_utc(cp.loc[ok, "sent"], cp.loc[ok, "quoter_tz"]).values
    nxt = cp.groupby("row").shift(-1)  # the message this one replies to
    pair = cp.party.eq("cloudstaff") & nxt.party.isin(["client", "client?"]) & cp.sent_utc.notna() & nxt.sent_utc.notna()
    resp = pd.DataFrame({
        "row": cp.row[pair], "thread_id": cp.thread_id[pair], "client": cp.client[pair],
        "client_mkey": nxt.mkey[pair], "reply_mkey": cp.mkey[pair], "replier": cp.from_email[pair],
        "client_sent_utc": pd.to_datetime(nxt.sent_utc[pair], utc=True),
        "reply_sent_utc": pd.to_datetime(cp.sent_utc[pair], utc=True),
    })
    resp["hours"] = (resp.reply_sent_utc - resp.client_sent_utc).dt.total_seconds() / 3600
    # one value per (client message, reply): median across the emails that quote the pair
    resp = (resp.groupby(["client_mkey", "reply_mkey"], as_index=False)
            .agg(thread_id=("thread_id", "first"), client=("client", "first"), replier=("replier", "first"),
                 client_sent_utc=("client_sent_utc", "min"), hours=("hours", "median"), copies=("row", "nunique")))
    resp["plausible"] = resp.hours.between(-0.25, 24 * 60)
    resp["hours"] = resp.hours.clip(lower=0)

    # ---- thread summary
    g = msgs.groupby("thread_id")
    summ = pd.DataFrame({
        "client": thread_client,
        "subject": g.subject_norm.agg(lambda s: s.dropna().mode().iat[0] if s.notna().any() else None),
        "messages": g.size(),
        "client_msgs": g.party.agg(lambda s: s.isin(["client", "client?"]).sum()),
        "cs_msgs": g.party.agg(lambda s: s.eq("cloudstaff").sum()),
        "staff_msgs": g.party.agg(lambda s: s.eq("cs_staff").sum()),
        "first": g.sent.min(), "last": g.sent.max(),
        "owner": g.Username.agg(lambda s: s.dropna().mode().iat[0] if s.notna().any() else None),
        "apologies": g.apology.agg(lambda s: s.notna().sum()),
        "complaint_kw_msgs": g.complaint_kw.sum(),
    })
    rp = resp[resp.plausible].groupby("thread_id").hours
    summ["replies_timed"] = rp.size()
    summ["median_reply_hours"] = rp.median()
    summ["max_reply_hours"] = rp.max()
    summ.index.name = "thread_id"

    keep = ["thread_id", "row", "pos", "mkey", "sent", "sent_is_date_only", "from_email", "from_name", "party",
            "from_client", "from_match", "thread_client", "Username", "subject", "apology", "complaint_kw",
            "complaint_hit", "template", "own"]
    msgs[keep].to_parquet(args.out_dir / "message_signals.parquet", compression="zstd")
    resp.to_parquet(args.out_dir / "responses.parquet")
    summ.reset_index().to_parquet(args.out_dir / "thread_summary.parquet")
    print(f"messages {len(msgs):,}  responses timed {len(resp):,} (plausible {resp.plausible.sum():,})  "
          f"threads {len(summ):,} (with client {summ.client.notna().sum():,})")


if __name__ == "__main__":
    main()
