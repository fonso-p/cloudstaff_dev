"""Split logged HubSpot emails into individual messages and rebuild threads.

Each body in the `data email` tab is one logged email: the newest message on
top, then the earlier messages it quotes, each under a header such as

    From: Anna Flores <annaf@cloudstaff.com>          (Outlook)
    Sent: Monday, 2 February 2026 1:33 PM
    To: Chris Goh <chris.goh@platypusnetworks.com.au>
    Subject: Re: Platypus Contract - query.

or `On Mon, Feb 2, 2026 at 1:33 PM Chris Goh <chris@x.com> wrote:` (Gmail).

This script:
  1. splits every body into messages (pos 0 = the newest, header-less message);
  2. gives the newest message a sender and time where possible, by finding the
     same text quoted (with a header) in a later email;
  3. de-duplicates messages that are quoted in many emails;
  4. links emails that share a message into one thread (union-find).

Inputs are the Parquet files from extract_email.py.

    python data_engineering/hubspot/threads.py --meta email.parquet --body email_body.parquet --out-dir <dir>

Writes <out-dir>/messages.parquet (one row per unique message) and
<out-dir>/thread_rows.parquet (which source rows belong to which thread) and
<out-dir>/copies.parquet (every message copy with its position in its logged email) and
<out-dir>/thread_keys.parquet (thread_id -> stable content-based thread_key; see thread_key.py).

Sent times are shown in the time zone of whoever's mail client wrote the
header, which can differ between messages in one thread (PH vs AU vs US).
`sent` is that local time, not UTC.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import time
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from dateutil import parser as dparser

CLOUDSTAFF_DOMAINS = ("cloudstaff.com", "cloudstaff.com.au", "cloudstaff.co.uk", "cloudstaff.ph")

EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
QUOTE_PREFIX = re.compile(r"^[\s>]*")
FROM_RE = re.compile(r"^(?:\*)?From:(?:\*)?\s*(.*)$", re.I)
SENT_RE = re.compile(r"^(?:\*)?(?:Sent|Date):(?:\*)?\s*(.*)$", re.I)
TO_RE = re.compile(r"^(?:\*)?To:(?:\*)?\s*(.*)$", re.I)
CC_RE = re.compile(r"^(?:\*)?Cc:(?:\*)?\s*(.*)$", re.I)
SUBJ_RE = re.compile(r"^(?:\*)?Subject:(?:\*)?\s*(.*)$", re.I)
ON_WROTE_RE = re.compile(r"^On (.{6,200}?)\s+wrote:\s*$", re.I | re.S)
SEPARATOR_RE = re.compile(r"^\s*(-{3,}\s*Original Message\s*-{3,}|_{10,}|-{10,})\s*$", re.I)
SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|sv|antw)\s*(\[\d+\])?\s*:\s*|\[external\]\s*|\[ext\]\s*)+", re.I)
TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}(?::\d{2})?(?:\s*[AaPp]\.?\s?[Mm]\b\.?)?")
YEAR_RE = re.compile(r"\b20\d{2}\b")


def is_cloudstaff(email: str | None) -> bool:
    return bool(email) and email.lower().split("@")[-1] in CLOUDSTAFF_DOMAINS


def first_email(s: str) -> str | None:
    m = EMAIL_RE.search(s or "")
    return m.group(0).lower().rstrip(".") if m else None


def all_emails(s: str) -> list[str]:
    seen: list[str] = []
    for e in EMAIL_RE.findall(s or ""):
        e = e.lower().rstrip(".")
        if e not in seen:
            seen.append(e)
    return seen


def name_of(s: str) -> str:
    s = re.sub(r"<[^>]*>+|\[mailto:[^\]]*\]|mailto:\S+", " ", s or "")
    s = EMAIL_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" \"'<>,")


def norm_subject(s: str | None) -> str:
    return re.sub(r"\s+", " ", SUBJECT_PREFIX.sub("", s or "")).strip().lower()


def norm_text(s: str) -> str:
    """Comparable text: quote marks, URLs and whitespace removed, lower case."""
    s = QUOTE_PREFIX.sub("", s)
    s = re.sub(r"(?m)^[\s>]+", "", s)
    s = re.sub(r"<?https?://\S+>?|\[cid:[^\]]*\]|\[https?://[^\]]*\]", " ", s)
    s = re.sub(r"[\W_]+", " ", s.lower())
    return s.strip()


def text_key(s: str, n: int = 400) -> str | None:
    t = norm_text(s)[:n]
    if len(t) < 25:
        return None
    return hashlib.md5(t.encode()).hexdigest()[:16]


def parse_when(raw: str, ref: pd.Timestamp) -> pd.Timestamp | None:
    """Parse a header date; numeric dates are tried day-first and month-first, keeping the one
    on or before the email's logged date that is closest to it."""
    if not raw:
        return None
    s = raw.replace(" ", " ").replace("\xa0", " ")
    s = re.sub(r"\bat\b", " ", s)
    s = re.sub(r"\(.*?\)|\b(GMT|UTC)[+-]?\d*:?\d*", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    cands = []
    for dayfirst in (True, False):
        try:
            d = dparser.parse(s, dayfirst=dayfirst, fuzzy=True, ignoretz=True)
            cands.append(pd.Timestamp(d))
        except (ValueError, OverflowError, TypeError):
            pass
    if not cands:
        return None
    lim = ref + pd.Timedelta(days=2)
    ok = [c for c in cands if pd.Timestamp("2015-01-01") <= c <= lim]
    if not ok:
        return None
    return max(ok)


def split_body(body: str, ref: pd.Timestamp) -> list[dict]:
    """Split one logged email into messages, newest first."""
    text = body.replace("_x000D_", "")
    lines = text.split("\n")
    clean = [QUOTE_PREFIX.sub("", ln).strip() for ln in lines]
    n = len(lines)
    heads: list[tuple[int, int, dict]] = []  # (start, body_start, header)
    i = 0
    while i < n:
        c = clean[i]
        m = FROM_RE.match(c)
        if m:
            h = {"from_raw": m.group(1)}
            j = i + 1
            # header fields may wrap; scan a few lines for Sent/To/Cc/Subject
            last = None
            while j < n and j <= i + 12:
                cj = clean[j]
                if not cj:
                    if "sent_raw" in h and ("subject" in h or "to_raw" in h):
                        break
                    j += 1
                    continue
                for key, rx in (("sent_raw", SENT_RE), ("to_raw", TO_RE), ("cc_raw", CC_RE), ("subject", SUBJ_RE)):
                    mm = rx.match(cj)
                    if mm and key not in h:
                        h[key] = mm.group(1)
                        last = key
                        break
                else:
                    if last in ("to_raw", "cc_raw") and "@" in cj and ":" not in cj[:12]:
                        h[last] += " " + cj  # wrapped recipient list
                    elif last == "subject" and "sent_raw" in h:
                        break
                    elif last is None and "@" in cj:
                        h["from_raw"] += " " + cj
                    else:
                        break
                j += 1
            if "sent_raw" in h:
                start = i - 1 if i > 0 and SEPARATOR_RE.match(clean[i - 1]) else i
                heads.append((start, j, h))
                i = j
                continue
        if c.startswith("On "):
            joined, k = c, i
            while not joined.rstrip().endswith("wrote:") and k < i + 3 and k + 1 < n:
                k += 1
                joined += " " + clean[k]
            mm = ON_WROTE_RE.match(joined)
            if mm:
                inner = mm.group(1)
                tm = TIME_RE.search(inner) or YEAR_RE.search(inner)
                date_raw = inner[: tm.end()] if tm else ""
                heads.append((i, k + 1, {"from_raw": inner[len(date_raw):], "sent_raw": date_raw}))
                i = k + 1
                continue
        i += 1

    msgs = []
    top_end = heads[0][0] if heads else n
    msgs.append({"pos": 0, "header": None, "text": "\n".join(lines[:top_end])})
    for idx, (start, bstart, h) in enumerate(heads):
        end = heads[idx + 1][0] if idx + 1 < len(heads) else n
        body_txt = "\n".join(QUOTE_PREFIX.sub("", ln) for ln in lines[bstart:end])
        msgs.append({"pos": idx + 1, "header": h, "text": body_txt})

    out = []
    for m in msgs:
        h = m["header"]
        rec = {"pos": m["pos"], "text": m["text"].strip()}
        if h:
            rec["from_email"] = first_email(h["from_raw"])
            rec["from_name"] = name_of(h["from_raw"])[:120]
            rec["sent_raw"] = h.get("sent_raw", "")[:80]
            rec["sent"] = parse_when(h.get("sent_raw", ""), ref)
            rec["to"] = ";".join(all_emails(h.get("to_raw", "")))
            rec["cc"] = ";".join(all_emails(h.get("cc_raw", "")))
            rec["subject"] = (h.get("subject") or "")[:300]
        out.append(rec)
    return out


class UnionFind:
    def __init__(self):
        self.p: dict = {}

    def find(self, x):
        p = self.p
        p.setdefault(x, x)
        root = x
        while p[root] != root:
            root = p[root]
        while p[x] != root:
            p[x], x = root, p[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, default=None,
                    help="Canonical raw_emails.parquet (ingest_schema.py); replaces --meta and --body")
    ap.add_argument("--meta", type=Path, default=None)
    ap.add_argument("--body", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--limit-groups", type=int, default=None, help="only the first N row groups (testing)")
    args = ap.parse_args()
    if args.raw is None and (args.meta is None or args.body is None):
        ap.error("Provide either --raw <raw_emails.parquet> or both --meta and --body")
    t0 = time.time()

    native_thread: pd.Series | None = None
    source_rows_df: pd.DataFrame | None = None
    raw_headers: pd.DataFrame | None = None

    if args.raw is not None:
        pf = pq.ParquetFile(args.raw)
        groups = range(pf.num_row_groups if args.limit_groups is None else args.limit_groups)
        meta_cols = [
            "source_system", "source_year", "source_row_id", "logged_utc", "logged_date",
            "has_exact_time", "owner_username", "from_email", "to_emails", "cc_emails",
            "subject", "native_thread_id", "native_company_id",
        ]
        m = pd.read_parquet(args.raw, columns=meta_cols)
        m["row"] = range(1, len(m) + 1)
        source_rows_df = m[["row", "source_system", "source_year", "source_row_id",
                            "native_thread_id", "native_company_id"]].copy()
        ts_exact = pd.to_datetime(m["logged_utc"], utc=True, errors="coerce").dt.tz_localize(None)
        ts_date = pd.to_datetime(m["logged_date"], errors="coerce")
        meta = pd.DataFrame({
            "row": m["row"],
            "timestamp": ts_exact.fillna(ts_date),
            "Username": m["owner_username"],
            "email_subject": m["subject"],
        }).set_index("row")
        raw_headers = pd.DataFrame({
            "row": m["row"],
            "raw_from": m["from_email"],
            "raw_to": m["to_emails"].map(lambda x: ";".join(x) if isinstance(x, (list, tuple)) and len(x) else None),
            "raw_cc": m["cc_emails"].map(lambda x: ";".join(x) if isinstance(x, (list, tuple)) and len(x) else None),
            "raw_utc": ts_exact,
            "raw_has_exact": m["has_exact_time"].astype(bool),
        }).set_index("row")
        if m["native_thread_id"].notna().any():
            native_thread = m.set_index("row")["native_thread_id"]

        recs = []
        row_cursor = 1
        for g in groups:
            t = pf.read_row_group(g, columns=["body"]).to_pandas()
            for body in t.body:
                row = row_cursor
                row_cursor += 1
                if not isinstance(body, str) or not body or body == "(blank)":
                    continue
                ref = meta.at[row, "timestamp"]
                for msg in split_body(body, ref):
                    msg["row"] = int(row)
                    recs.append(msg)
            print(f"  group {g + 1}/{len(groups)}: {len(recs):,} messages ({time.time() - t0:.0f}s)")
    else:
        meta = pd.read_parquet(args.meta, columns=["row", "timestamp", "Username", "email_subject"]).set_index("row")
        pf = pq.ParquetFile(args.body)
        groups = range(pf.num_row_groups if args.limit_groups is None else args.limit_groups)

        recs = []
        for g in groups:
            t = pf.read_row_group(g).to_pandas()
            for row, body in zip(t.row, t.body):
                if body == "(blank)":
                    continue
                ref = meta.at[row, "timestamp"]
                for m in split_body(body, ref):
                    m["row"] = int(row)
                    recs.append(m)
            print(f"  group {g + 1}/{len(groups)}: {len(recs):,} messages ({time.time() - t0:.0f}s)")
    msgs = pd.DataFrame(recs)
    for col in ("from_email", "from_name", "sent", "to", "cc", "subject"):
        if col not in msgs.columns:
            msgs[col] = None
    msgs["logged_date"] = msgs.row.map(meta.timestamp)
    msgs["Username"] = msgs.row.map(meta.Username)
    msgs.loc[msgs.pos == 0, "subject"] = msgs.loc[msgs.pos == 0, "row"].map(meta.email_subject)
    msgs["tkey"] = msgs.text.map(text_key)

    # Outlook often shows internal senders by display name only; borrow the address
    # that name has in other headers when it has exactly one.
    named = msgs[msgs.from_email.notna() & msgs.from_name.fillna("").str.len().gt(3)]
    by_name = named.groupby(named.from_name.str.lower()).from_email.agg(lambda s: s.mode().iat[0] if s.nunique() == 1 else None)
    miss = (msgs.pos > 0) & msgs.from_email.isna() & msgs.from_name.notna()
    msgs.loc[miss, "from_email"] = msgs.loc[miss, "from_name"].str.lower().map(by_name.dropna())
    msgs["from_email_from_name"] = miss & msgs.from_email.notna()

    # --- give top messages a sender/time from a quoted copy elsewhere (and source headers when --raw provides them)
    quoted = msgs[(msgs.pos > 0) & msgs.tkey.notna() & msgs.from_email.notna()]
    qinfo = (
        quoted.sort_values("sent")
        .groupby("tkey")
        .agg(q_from=("from_email", "first"), q_name=("from_name", "first"), q_sent=("sent", "first"),
             q_to=("to", "first"), q_cc=("cc", "first"))
    )
    top = msgs.pos == 0
    j = msgs.loc[top, ["tkey"]].join(qinfo, on="tkey")
    for a, b in (("from_email", "q_from"), ("from_name", "q_name"), ("sent", "q_sent"), ("to", "q_to"), ("cc", "q_cc")):
        msgs.loc[top, a] = j[b]
    msgs["sent_is_utc"] = False
    if raw_headers is not None:
        rh = msgs.loc[top, ["row"]].join(raw_headers, on="row")
        msgs.loc[top, "from_email"] = rh["raw_from"].combine_first(msgs.loc[top, "from_email"])
        msgs.loc[top, "to"] = rh["raw_to"].combine_first(msgs.loc[top, "to"])
        msgs.loc[top, "cc"] = rh["raw_cc"].combine_first(msgs.loc[top, "cc"])
        has_exact = rh["raw_has_exact"].fillna(False).to_numpy()
        top_idx = msgs.index[top]
        msgs.loc[top_idx[has_exact], "sent"] = rh["raw_utc"].to_numpy()[has_exact]
        msgs.loc[top_idx[has_exact], "sent_is_utc"] = True
    msgs["top_matched"] = top & msgs.from_email.notna()

    # unmatched top messages: infer side from the signature, else from the message they reply to
    unk = top & msgs.from_email.isna()
    sig_cs = msgs.text.str.contains(r"(?i)@cloudstaff\.com|cloudstaff\.com/resources/signature", regex=True)
    nxt = msgs[msgs.pos == 1].set_index("row").from_email
    replied_to_cs = msgs.row.map(nxt).map(is_cloudstaff, na_action="ignore").fillna(False).astype(bool)
    msgs["side"] = msgs.from_email.map(lambda e: "cloudstaff" if is_cloudstaff(e) else "external", na_action="ignore")
    msgs.loc[unk & sig_cs, "side"] = "cloudstaff"
    msgs.loc[unk & ~sig_cs & replied_to_cs, "side"] = "external?"
    msgs.loc[msgs.side.isna(), "side"] = "unknown"
    # top messages with no quoted copy and no exact source timestamp are dated by the log date only
    no_time = top & msgs.sent.isna()
    msgs.loc[no_time, "sent"] = msgs.loc[no_time, "logged_date"]
    msgs["sent_is_date_only"] = no_time

    # --- de-duplicate: same text from the same sender is one message
    msgs["linkable"] = msgs.tkey.notna()
    msgs["mkey"] = msgs.tkey.fillna("row" + msgs.row.astype(str) + "_" + msgs.pos.astype(str))
    sender = msgs.from_email.fillna(msgs.from_name.str.lower()).replace("", None).fillna(msgs.side)
    msgs["mkey"] = sender + "|" + msgs.mkey

    # Template text (one sales email sent to many prospects, a standard reply) would chain
    # unrelated conversations together. A real message is logged as the newest message
    # once or twice, and every quoted copy of it shows the same recipients.
    to_set = msgs.to.fillna("").map(lambda s: ";".join(sorted(s.split(";"))) if s else None)
    top_rows = msgs[msgs.pos == 0].groupby("mkey").row.nunique()
    to_sets = to_set[msgs.pos > 0].groupby(msgs.mkey[msgs.pos > 0]).nunique()
    template = set(top_rows[top_rows > 3].index) | set(to_sets[to_sets > 2].index)
    msgs["template"] = msgs.mkey.isin(template)
    msgs.loc[msgs.template, "linkable"] = False
    print(f"template messages (not used for linking): {len(template):,} keys, {msgs.template.sum():,} copies")

    # Link only emails that share a message and a subject (Re:/Fw: prefixes ignored).
    row_subject = msgs.row.map(meta.email_subject).map(norm_subject)
    uf = UnionFind()
    for row, k, linkable, subj in zip(msgs.row, msgs.mkey, msgs.linkable, row_subject):
        uf.find("r" + str(row))
        if linkable:  # messages too short to fingerprint link nothing
            uf.union("r" + str(row), "m" + k + "|" + subj)
    msgs["thread_id"] = msgs.row.map(lambda r: uf.find("r" + str(r)))
    roots = {r: i for i, r in enumerate(msgs.thread_id.unique())}
    msgs["thread_id"] = msgs.thread_id.map(roots).astype("int32")

    thread_rows = msgs[["row", "thread_id"]].drop_duplicates()
    # every copy's position in its logged email: pos k replies to pos k+1, and the header time
    # of pos k was written by the mail client of whoever wrote pos k-1 (needed for time zones)
    copies = msgs[["row", "pos", "thread_id", "mkey", "from_email", "side", "sent", "sent_is_date_only", "sent_is_utc", "template"]].copy()
    copies["sent"] = pd.to_datetime(copies.sent)
    # one row per unique message: prefer a quoted copy (it has a header), then the longest text
    msgs["has_header"] = msgs.pos > 0
    msgs["tlen"] = msgs.text.str.len()
    uniq = (
        msgs.sort_values(["has_header", "tlen"], ascending=False)
        .drop_duplicates(["thread_id", "mkey"])
        .drop(columns=["has_header", "tlen"])
    )
    uniq["subject_norm"] = uniq.subject.map(norm_subject)
    uniq["sent"] = pd.to_datetime(uniq.sent)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    uniq.to_parquet(args.out_dir / "messages.parquet", compression="zstd")
    thread_rows.to_parquet(args.out_dir / "thread_rows.parquet")
    copies.to_parquet(args.out_dir / "copies.parquet", compression="zstd")
    # stable content-based thread keys (thread_key.py): survive a rebuild where thread_id does not
    from thread_key import keys
    keys(copies, meta.email_subject, native=native_thread).to_parquet(args.out_dir / "thread_keys.parquet")
    if source_rows_df is not None:
        source_rows_df.to_parquet(args.out_dir / "source_rows.parquet")
    print(
        f"{len(msgs):,} message copies -> {len(uniq):,} unique messages in {uniq.thread_id.nunique():,} threads "
        f"({time.time() - t0:.0f}s)"
    )


if __name__ == "__main__":
    main()
