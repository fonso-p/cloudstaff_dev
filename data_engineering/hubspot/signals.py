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
the message above it in the same logged email). message_utc() learns each quoter's offset from the data
(a US-based account manager is on US time; from 2026-12-15 a whole zone with daylight saving where one fits,
else a fixed offset); quoters with neither fall back to Asia/Manila for
Cloudstaff and staff, the MyStaff zone for clients (`approx`). Reply times use these per-message UTC times
(from 2026-12-15; before, the Manila rule per copy). message_signals carries sent_utc and utc_approx.
Pasted Cloudstaff emails (pasted.py) are dropped from a non-Cloudstaff sender's `own` text.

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
# zones a quoter's header times are matched against (message_utc): a fixed offset would be an hour out for
# half the year wherever daylight saving applies. Order breaks ties (Manila before Perth, both UTC+8).
CANDIDATE_ZONES = ["Asia/Manila", "Australia/Perth", "Australia/Brisbane", "Australia/Sydney", "Australia/Adelaide",
                   "Australia/Darwin", "Pacific/Auckland", "Asia/Kolkata", "Asia/Dubai", "Europe/London",
                   "Europe/Amsterdam", "UTC", "America/New_York", "America/Chicago", "America/Denver",
                   "America/Phoenix", "America/Los_Angeles", "Pacific/Honolulu"]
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
OUTLOOK_BANNER_RE = re.compile(r"(?i)don['’]t often get email from\s+([\w.+'-]+@[\w-]+(?:\.[\w-]+)+)")
AT_MENTION_RE = re.compile(r"(?<![\w.+'-])@[^@\n]{1,60}<mailto:[^>]+>|(?<![\w.+'-])@[\w.+'-]+@[\w.-]+", re.I)
EMAIL_IN_TEXT_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
CS_SIG_URL_RE = re.compile(
    r"(?i)cloudstaff\.com/resources/signature|images\.cloudstaff\.com|bookwithme/user/[^>\s]+@cloudstaff\.com"
)
URL_STRIP_RE = re.compile(r"<?https?://\S+>?", re.I)


def _banner_email(text: str) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    m = OUTLOOK_BANNER_RE.search(text[:350])
    return m.group(1).lower().rstrip(".") if m else None


def _sig_tail(clean: str) -> str:
    """Signature / sign-off region of a message: from SIG_CUT onward if present, else last 20 non-empty lines."""
    m = SIG_CUT.search(clean)
    if m:
        return clean[m.start():]
    lines = [ln for ln in clean.splitlines() if ln.strip()]
    return "\n".join(lines[-20:])


def _infer_nosender_party(
    msgs: pd.DataFrame,
    dmap: pd.DataFrame,
    staff_emails_global: set[str],
) -> pd.Series:
    """Classify no-sender messages (from_email is null) in signals.py without touching threads.py / mkey.

    Priority:
      1. Outlook external-sender banner ("don't often get email from <addr>") -> resolved like a recorded sender.
      2. Known cs_staff email/name in the sign-off -> "cs_staff".
      3. Known client contact email/name of the thread in the sign-off -> "client?".
      4. Cloudstaff signature (signature URLs, or @cloudstaff.* in the sign-off after stripping @-mentions & URLs)
         -> "cloudstaff".
      5. Replied to Cloudstaff (side == "external?") in a client thread -> "client?", else "other_external".
      6. Fallback -> "unknown".
    """
    nosend = msgs.from_email.isna()
    out = msgs.party.copy()
    if not nosend.any():
        return out

    # Build per-thread known contact lookups from recorded senders
    has_sender = ~nosend
    def _contact_maps(sub: pd.DataFrame) -> tuple[dict, dict]:
        em_map: dict = {}
        nm_map: dict = {}
        for th, em, nm in zip(sub.thread_id, sub.from_email, sub.from_name):
            if isinstance(em, str) and "@" in em:
                em_map.setdefault(th, set()).add(em.lower())
            if isinstance(nm, str):
                nm_c = re.sub(r"\s+", " ", nm).strip().lower()
                if len(nm_c) >= 5 and " " in nm_c:
                    nm_map.setdefault(th, set()).add(nm_c)
        return em_map, nm_map

    staff_em_th, staff_nm_th = _contact_maps(msgs[has_sender & msgs.party.eq("cs_staff")])
    client_em_th, client_nm_th = _contact_maps(msgs[has_sender & msgs.party.eq("client")])
    dmap_client = dmap.shortcode.to_dict()
    cs_doms = tuple(f"@{d}" for d in CLOUDSTAFF)

    sub = msgs.loc[nosend, ["thread_id", "side", "thread_client", "text", "_banner_email"]]
    results = []
    for th, side, tc, txt, bem in zip(sub.thread_id, sub.side, sub.thread_client, sub.text, sub._banner_email):
        # 1. Exact sender from Outlook external-sender banner
        if isinstance(bem, str) and "@" in bem:
            bdom = bem.split("@")[-1]
            if bem in staff_emails_global:
                results.append("cs_staff")
            elif bdom in CLOUDSTAFF:
                results.append("cloudstaff")
            elif pd.notna(dmap_client.get(bdom)):
                results.append("client")
            elif registrable(bdom) in FREEMAIL:
                results.append("freemail")
            elif SYSTEM_SENDER.match(bem):
                results.append("system")
            else:
                results.append("other_external")
            continue

        s = txt if isinstance(txt, str) else ""
        clean = AT_MENTION_RE.sub(" ", s)
        tail = _sig_tail(clean)
        tail_emails = {e.lower().rstrip(".") for e in EMAIL_IN_TEXT_RE.findall(URL_STRIP_RE.sub(" ", tail))}

        # 2. Exact email in sign-off: cs_staff > known client > Cloudstaff signature
        s_ems = staff_em_th.get(th)
        if (tail_emails & staff_emails_global) or (s_ems and (tail_emails & s_ems)):
            results.append("cs_staff")
            continue

        c_ems = client_em_th.get(th)
        if c_ems and (tail_emails & c_ems):
            results.append("client?")
            continue

        if CS_SIG_URL_RE.search(clean) or any(e.endswith(cs_doms) for e in tail_emails):
            results.append("cloudstaff")
            continue

        # 3. Known full name in the last 10 non-empty lines (when no signature email matched)
        short_tail = "\n".join([ln for ln in clean.splitlines() if ln.strip()][-10:]).lower()
        s_nms = staff_nm_th.get(th)
        if s_nms and any(n in short_tail for n in s_nms):
            results.append("cs_staff")
            continue

        c_nms = client_nm_th.get(th)
        if c_nms and any(n in short_tail for n in c_nms):
            results.append("client?")
            continue

        # 4. External reply in a client thread -> client?
        if side == "external?":
            results.append("client?" if pd.notna(tc) else "other_external")
            continue

        results.append("unknown")

    out.loc[nosend] = results
    return out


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
    usual offset (half-hour steps, 3+ messages, 60%+ agreement) is used. From 2026-12-15 a zone from
    CANDIDATE_ZONES replaces the fixed offset when it fits the quoter's references at least as well (within 5
    points): it follows daylight saving, which a fixed offset gets an hour wrong for half the year. A US-based
    account manager is then on US time, not Manila. Quoters with no learned offset fall back to the old rule (Cloudstaff
    and staff: Manila; client: MyStaff zone) and, if none applies, the thread client's zone or Manila; those
    times are `approx`. Messages with a date only get no UTC time.
    Returns mkey -> utc, approx (the median over the message's copies; learned/exact copies win)."""
    ms = pd.read_parquet(work / "signals" / "message_signals.parquet", columns=["mkey", "party", "thread_client"])
    import pyarrow.parquet as pq
    cp_path = work / "threads" / "copies.parquet"
    avail = set(pq.read_schema(cp_path).names)
    cp_cols = ["row", "pos", "mkey", "from_email", "sent", "sent_is_date_only"]
    if "sent_is_utc" in avail:
        cp_cols.append("sent_is_utc")
    cp = pd.read_parquet(cp_path, columns=cp_cols)
    party = ms.drop_duplicates("mkey").set_index("mkey").party
    client = ms.drop_duplicates("mkey").set_index("mkey").thread_client
    logged = pd.read_parquet(work / "threads" / "messages.parquet", columns=["row", "Username"])
    return utc_by_mkey(cp, party, client, logged)


def utc_by_mkey(cp: pd.DataFrame, party: pd.Series, client: pd.Series, logged: pd.DataFrame,
                zones: bool = True) -> pd.DataFrame:
    """message_utc's work, from frames: copies (row, pos, mkey, from_email, sent, sent_is_date_only[, sent_is_utc]),
    mkey -> party, mkey -> thread client, and (row, Username) of the logged emails. signals.py calls this directly.

    Copies with `sent_is_utc=True` (e.g. pos == 0 rows from raw_emails.parquet with exact logged_utc) are kept
    directly as exact UTC without quoter timezone conversion, and also act as reference UTC times for learning
    quoter offsets/zones on quoted copies of the same mkey.
    """
    tz_by_client = client_tz(load_clients())
    cols = ["row", "pos", "mkey", "from_email", "sent", "sent_is_date_only"]
    has_utc_col = "sent_is_utc" in cp.columns
    if has_utc_col:
        cols.append("sent_is_utc")
    cp = cp[cols].sort_values(["row", "pos"]).copy()
    if not has_utc_col:
        cp["sent_is_utc"] = False
    else:
        cp["sent_is_utc"] = cp["sent_is_utc"].fillna(False).astype(bool)
    above = cp.groupby("row").shift(1)
    cp["quoter"] = above.mkey.map(party)
    cp["quoter_email"] = above.from_email.str.lower()
    # a Cloudstaff quoter with no address on record: the HubSpot user who logged the email (the newest
    # message's sender in 97% of logged emails where that sender is a known Cloudstaff address)
    logger = logged[["row", "Username"]].dropna().drop_duplicates("row").set_index("row").Username.str.lower() + "@cloudstaff.com"
    gap = cp.quoter_email.isna() & cp.quoter.eq("cloudstaff")
    cp.loc[gap, "quoter_email"] = cp.row[gap].map(logger)
    is_utc = cp["sent_is_utc"]
    ok = (cp.pos.gt(0) | is_utc) & cp.sent.notna() & ~cp.sent_is_date_only.fillna(False).astype(bool)
    cp = cp[ok].copy()
    is_utc = cp["sent_is_utc"]
    ctz = cp.mkey.map(client).map(tz_by_client)

    # 1. reference times: exact source UTC copies (pos == 0 from raw_emails) + copies quoted by a client contact in a known zone
    exact_ref = (
        pd.to_datetime(cp.loc[is_utc, "sent"]).groupby(cp.loc[is_utc, "mkey"]).median()
        if is_utc.any() else pd.Series(dtype="datetime64[ns]")
    )
    ref = cp[~is_utc & cp.quoter.isin(["client", "client?"]) & ctz.notna()].copy()
    if len(ref):
        ref["utc"] = to_utc(ref.sent, ctz[ref.index]).dt.tz_localize(None)
        client_ref = ref.dropna(subset=["utc"]).groupby("mkey").utc.median()
    else:
        client_ref = pd.Series(dtype="datetime64[ns]")
    ref_utc = exact_ref.combine_first(client_ref)

    # 2. each quoter's usual offset (local - UTC), from quoted messages that also have a reference time
    o = cp[~is_utc & cp.quoter_email.notna() & cp.mkey.isin(ref_utc.index)]
    if len(o):
        off = ((o.sent - o.mkey.map(ref_utc)).dt.total_seconds() / 1800).round() / 2     # hours, half-hour steps
        off = off[off.abs() <= 14]
    else:
        off = pd.Series(dtype="float64")
    learned, zone = {}, {}
    qe = o.quoter_email[off.index]
    if zones and len(off):
        # the offset each candidate zone had at each reference time (daylight saving included)
        ru = pd.DatetimeIndex(o.mkey.map(ref_utc)[off.index])
        zoff = pd.DataFrame({z: (ru.tz_localize("UTC").tz_convert(z).tz_localize(None) - ru).total_seconds() / 3600
                             for z in CANDIDATE_ZONES}, index=off.index)
        hit = zoff.sub(off, axis=0).abs().le(0.25)
        zshare = hit.groupby(qe).mean()
    for q, s in off.groupby(qe):
        vc = s.value_counts()
        if len(s) >= 3 and vc.iat[0] / len(s) >= 0.6:
            learned[q] = vc.index[0]
        if zones and len(s) >= 3:
            # a zone that fits at least as well as the fixed offset wins: it follows daylight saving
            zs = zshare.loc[q]
            if zs.max() >= 0.6 and zs.max() >= vc.iat[0] / len(s) - 0.05:
                zone[q] = zs.idxmax()
    # 3. UTC per copy: exact source UTC, else learned zone, else learned offset, else the old rule, else a guess
    lz = cp.quoter_email.map(zone)
    lo = cp.quoter_email.map(learned).where(lz.isna())
    cp["utc"] = pd.NaT
    cp["approx"] = True
    if is_utc.any():
        cp.loc[is_utc, "utc"] = pd.to_datetime(cp.loc[is_utc, "sent"]).values
        cp.loc[is_utc, "approx"] = False
    hz, ho = (~is_utc) & lz.notna(), (~is_utc) & lo.notna()
    if hz.any():
        cp.loc[hz, "utc"] = to_utc(cp.sent[hz], lz[hz]).dt.tz_localize(None).values
        cp.loc[hz, "approx"] = False
    if ho.any():
        cp.loc[ho, "utc"] = cp.sent[ho] - pd.to_timedelta(lo[ho], unit="h")
        cp.loc[ho, "approx"] = False
    rest = ~is_utc & ~hz & ~ho
    if rest.any():
        rule = np.where(cp.quoter.isin(["cloudstaff", "cs_staff"]), CS_TZ,
                        np.where(cp.quoter.isin(["client", "client?"]), ctz, None))
        rule = pd.Series(rule, index=cp.index).where(lambda s: s.notna(), ctz.fillna(CS_TZ))
        cp.loc[rest, "utc"] = to_utc(cp.sent[rest], rule[rest]).dt.tz_localize(None).values
        # a client quoter in a known zone is as good as a learned offset
        cp.loc[rest & cp.quoter.isin(["client", "client?"]) & ctz.notna(), "approx"] = False
    cp = cp[cp.utc.notna()]
    per_copy = cp[["row", "pos", "utc", "approx"]].copy()
    best = cp.groupby("mkey").approx.transform("min")
    cp = cp[cp.approx == best]
    out = cp.groupby("mkey").agg(utc=("utc", "median"), approx=("approx", "first"))
    out.attrs["learned"] = len(learned)
    out.attrs["zones"] = len(zone)
    out.attrs["exact_top"] = int(is_utc.sum())
    out.attrs["per_copy"] = per_copy     # each copy's own UTC time (row, pos): used for reply pairs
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
    msgs["_banner_email"] = None
    nosend_mask = msgs.from_email.isna()
    if nosend_mask.any():
        msgs.loc[nosend_mask, "_banner_email"] = msgs.loc[nosend_mask, "text"].map(_banner_email)
    all_doms = pd.concat([
        msgs.from_dom,
        msgs["_banner_email"].map(dom),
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
        [msgs.from_email.notna() & msgs.side.eq("cloudstaff"), msgs.from_client.notna(), reg.isin(FREEMAIL),
         msgs.from_email.fillna("").str.match(SYSTEM_SENDER.pattern),
         msgs.from_email.notna() & msgs.side.str.startswith("external")],
        ["cloudstaff", "client", "freemail", "system", "other_external"], default="unknown",
    )
    # offshore staff writing from a client-issued address
    staff_emails_global: set[str] = set()
    if not args.no_roster:
        from scrub import client_issued_staff, load_roster, HANDLE
        staff, _ = client_issued_staff(load_roster(cache=args.threads.parent / "staff_roster.parquet"))
        staff_emails_global = set(staff.customer_email)
        # only handles shaped like Cloudstaff usernames (nickname + surname initials: AnnaF, JazzyB), so a
        # client called "(Bob)" in a display name is not taken for staff
        u = staff.username.dropna()
        handles = set(u[u.str.fullmatch(r"[A-Z]?[a-z]{2,}[A-Z]{1,2}")].str.lower())
        handle = msgs.from_name.fillna("").str.extract(HANDLE.pattern, expand=False).str.lower()
        is_staff = msgs.party.isin(["client", "client?", "other_external", "freemail", "unknown"]) & (
            msgs.from_email.fillna("").str.lower().isin(staff_emails_global) | handle.isin(handles))
        msgs.loc[is_staff, "party"] = "cs_staff"
        print(f"cs_staff (headered): {int(is_staff.sum()):,} messages from {msgs.from_email[is_staff].str.lower().nunique():,} addresses")

    # no-sender messages (pos == 0 with no recorded from_email): Outlook banner, sign-off contacts, Cloudstaff sig, else external? -> client?
    msgs["party"] = _infer_nosender_party(msgs, dmap, staff_emails_global)
    msgs.drop(columns=["_banner_email"], inplace=True)
    print("no-sender party:", msgs.loc[nosend_mask, "party"].value_counts().to_dict())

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

    # ---- UTC time per message (message_utc: each quoter's offset learned from the data, else the old rule)
    party_by_key = msgs.drop_duplicates("mkey").set_index("mkey").party
    client_by_key = msgs.drop_duplicates("mkey").set_index("mkey").thread_client
    utc = utc_by_mkey(copies, party_by_key, client_by_key, msgs[["row", "Username"]])
    msgs["sent_utc"] = msgs.mkey.map(utc.utc)
    msgs["utc_approx"] = msgs.mkey.map(utc.approx)
    print(f"UTC times: {msgs.sent_utc.notna().mean():.0%} of messages ({(msgs.utc_approx == False).sum():,} exact or learned); "  # noqa: E712
          f"quoters with a learned zone {utc.attrs['zones']:,}, offset {utc.attrs['learned']:,}")

    # ---- response times from reply pairs inside each logged email (pos k replies to pos k+1). Until
    # 2026-12-15 the quoter's zone came from the Manila rule (quoted copies only). Now: the quoter's learned
    # zone (DST-aware), else learned offset, else the old rule. On the 42,579 pairs both methods time, 94.9%
    # are plausible (vs 94.6%); timing by the per-message median instead gave 94.6%, a fixed offset 93.3%.
    cp = copies.sort_values(["row", "pos"]).copy()
    cp["party"] = cp.mkey.map(party_by_key)
    cp["client"] = cp.mkey.map(client_by_key)
    # each copy's own header time, converted with its own quoter's zone (consistent within one logged
    # email); the message's UTC time only where the copy has none (e.g. the newest, header-less message)
    pc = utc.attrs["per_copy"].set_index(["row", "pos"])
    ci = pd.MultiIndex.from_frame(cp[["row", "pos"]])
    cp["sent_utc"] = pc.utc.reindex(ci).values
    cp["approx"] = pc.approx.reindex(ci).values
    miss = cp.sent_utc.isna()
    cp.loc[miss, "sent_utc"] = cp.mkey[miss].map(utc.utc)
    cp.loc[miss, "approx"] = cp.mkey[miss].map(utc.approx)
    nxt = cp.groupby("row").shift(-1)  # the message this one replies to
    pair = cp.party.eq("cloudstaff") & nxt.party.isin(["client", "client?"]) & cp.sent_utc.notna() & nxt.sent_utc.notna()
    resp = pd.DataFrame({
        "row": cp.row[pair], "thread_id": cp.thread_id[pair], "client": cp.client[pair],
        "client_mkey": nxt.mkey[pair], "reply_mkey": cp.mkey[pair], "replier": cp.from_email[pair],
        "client_sent_utc": pd.to_datetime(nxt.sent_utc[pair]).dt.tz_localize("UTC"),
        "reply_sent_utc": pd.to_datetime(cp.sent_utc[pair]).dt.tz_localize("UTC"),
        "approx": cp.approx[pair].fillna(True).astype(bool) | nxt.approx[pair].fillna(True).astype(bool),
    })
    resp["hours"] = (resp.reply_sent_utc - resp.client_sent_utc).dt.total_seconds() / 3600
    # one value per (client message, reply); with per-message UTC every copy of the pair gives the same value
    resp = (resp.groupby(["client_mkey", "reply_mkey"], as_index=False)
            .agg(thread_id=("thread_id", "first"), client=("client", "first"), replier=("replier", "first"),
                 client_sent_utc=("client_sent_utc", "min"), hours=("hours", "median"), approx=("approx", "max"),
                 copies=("row", "nunique")))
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
            "complaint_hit", "template", "own", "sent_utc", "utc_approx"]
    msgs[keep].to_parquet(args.out_dir / "message_signals.parquet", compression="zstd")
    resp.to_parquet(args.out_dir / "responses.parquet")
    summ.reset_index().to_parquet(args.out_dir / "thread_summary.parquet")
    print(f"messages {len(msgs):,}  responses timed {len(resp):,} (plausible {resp.plausible.sum():,})  "
          f"threads {len(summ):,} (with client {summ.client.notna().sum():,})")


if __name__ == "__main__":
    main()
