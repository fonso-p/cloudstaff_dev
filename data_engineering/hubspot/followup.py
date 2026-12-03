"""Client threads with no Cloudstaff reply in the thread, and whether Cloudstaff followed up elsewhere.

A client email can be answered outside its thread: a reply under a new subject (threads only link emails
that share a subject), an email to someone else at the client, or a call, meeting or task. For each
"unanswered" thread this looks, within --days after the client's last message, for:
  - same_contact: a Cloudstaff email (any thread) sent to that client sender's address
  - same_client:  a Cloudstaff email (any thread) to anyone at the same client
  - activity:     a logged call, meeting or task linked to the client (timeline.py)

    python followup.py --signals <dir> --threads <dir> --catalog <dir> --timeline <dir> [--days 7]

Writes <catalog>/unanswered.parquet: thread_id, client, last_client_sent, contact, followup (best of
same_contact > activity > same_client > none), days to it, and a plain-English note that thread_sample.py
adds to the digest so the labeller knows what happened outside the thread.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

UNANSWERED_EXCLUDE_TOPICS = ["system", "lead_alert"]


def unanswered_threads(cat: pd.DataFrame) -> pd.DataFrame:
    """Client threads where the client wrote and Cloudstaff did not (in the logged emails)."""
    return cat[cat.client.notna() & (cat.client_msgs > 0) & (cat.cs_msgs == 0) & (cat.template_share < 0.5)
               & ~cat.topic.isin(UNANSWERED_EXCLUDE_TOPICS)]


def main() -> None:
    ap = argparse.ArgumentParser()
    for a in ("signals", "threads", "catalog", "timeline"):
        ap.add_argument(f"--{a}", type=Path, required=True)
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()

    cat = pd.read_parquet(args.catalog / "thread_catalog.parquet")
    un = unanswered_threads(cat)[["thread_id", "client"]]
    ms = pd.read_parquet(args.signals / "message_signals.parquet",
                         columns=["thread_id", "mkey", "sent", "party", "from_email", "thread_client"])
    ms["sent"] = pd.to_datetime(ms.sent, errors="coerce")
    last = (ms[ms.thread_id.isin(un.thread_id) & ms.party.isin(["client", "client?"])]
            .sort_values("sent").groupby("thread_id").tail(1)
            [["thread_id", "sent", "from_email"]].rename(columns={"sent": "last_client_sent", "from_email": "contact"}))
    un = un.merge(last, on="thread_id", how="left")
    un["contact"] = un.contact.str.lower()

    # Cloudstaff emails with their recipients
    rc = pd.read_parquet(args.threads / "messages.parquet", columns=["mkey", "to", "cc"]).drop_duplicates("mkey")
    cs = ms[ms.party.eq("cloudstaff")].drop_duplicates("mkey").merge(rc, on="mkey", how="left")
    cs["rcpt"] = (cs.to.fillna("") + ";" + cs.cc.fillna("")).str.lower().str.split(";")
    to_contact = cs[["sent", "rcpt"]].explode("rcpt")
    to_contact = to_contact[to_contact.rcpt.str.contains("@", na=False)].rename(columns={"rcpt": "contact"})
    to_contact["contact"] = to_contact.contact.str.strip()
    to_client = cs.dropna(subset=["thread_client"])[["sent", "thread_client"]].rename(columns={"thread_client": "client"})

    tl = pd.read_parquet(args.timeline / "client_timeline.parquet", columns=["client", "date", "event"])
    act = tl[tl.event.isin(["meeting", "call", "task", "call (mentioned in email)"])].rename(columns={"date": "sent"})
    act["sent"] = pd.to_datetime(act.sent)

    win = pd.Timedelta(days=args.days)

    def first_after(left: pd.DataFrame, right: pd.DataFrame, key: str, name: str, extra: str | None = None):
        j = left[["thread_id", key, "last_client_sent"]].dropna().merge(right, on=key)
        # same day counts (activities are dated, not timed); otherwise strictly after the client's message
        j = j[(j.sent >= j.last_client_sent.dt.normalize()) & (j.sent <= j.last_client_sent + win)]
        if name != "activity":
            j = j[j.sent > j.last_client_sent]
        j = j.sort_values("sent").groupby("thread_id").head(1)
        out = j.set_index("thread_id")
        res = pd.DataFrame({f"{name}_days": ((out.sent - out.last_client_sent).dt.total_seconds() / 86400).clip(lower=0)})
        if extra:
            res[f"{name}_type"] = out[extra]
        return res

    un = un.set_index("thread_id")
    un = un.join(first_after(un.reset_index(), to_contact, "contact", "same_contact"))
    un = un.join(first_after(un.reset_index(), act, "client", "activity", extra="event"))
    un = un.join(first_after(un.reset_index(), to_client, "client", "same_client"))
    un["followup"] = np.select([un.same_contact_days.notna(), un.activity_days.notna(), un.same_client_days.notna()],
                               ["same_contact", "activity", "same_client"], default="none")

    def note(r) -> str:
        d = lambda x: f"{x:.0f} day(s)" if x >= 1 else "the same day"
        if r.followup == "same_contact":
            return f"Outside this thread, Cloudstaff emailed this client contact {d(r.same_contact_days)} after their last message."
        if r.followup == "activity":
            return f"Outside this thread, a {r.activity_type} with this client was logged {d(r.activity_days)} after their last message."
        if r.followup == "same_client":
            return f"Outside this thread, Cloudstaff emailed someone else at this client {d(r.same_client_days)} after; not this contact."
        return f"No Cloudstaff email, call or meeting with this client was logged within {args.days} days after their last message."

    un["note"] = un.apply(note, axis=1)
    un.reset_index().to_parquet(args.catalog / "unanswered.parquet")
    print(f"unanswered client threads: {len(un):,}; follow-up within {args.days} days:")
    print((un.followup.value_counts(normalize=True).round(3)).to_dict())
    print("median days:", un[["same_contact_days", "activity_days", "same_client_days"]].median().round(2).to_dict())


if __name__ == "__main__":
    main()
