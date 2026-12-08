"""Find the email in each complaint thread where the client complains.

The full run labels threads, not emails, but every `complaint` signal carries an evidence quote copied
from the thread. This finds the digest message holding that quote and links it back to the original
HubSpot email through `index.parquet` (mkey + xlsx row).

Match rules, in order:
- quote found in exactly one message                      -> that message ("single")
- found in several (repeats, quoted replies)              -> the earliest client-side one, else the
                                                             earliest ("multiple")
- the quote sits in a Cloudstaff message (an apology, or
  Cloudstaff relaying the client's words)                 -> the latest non-Cloudstaff message before it
                                                             ("before_cs_reply")
- not found in one message (spans messages, in subject)   -> left unplaced ("none")

Usage: python data_engineering/hubspot/complaint_emails.py <full_run> [--signal complaint]
Writes <full_run>/complaint_emails.parquet (local only: holds sender addresses via mkey) and prints a summary.
"""
import argparse
import ast
import json
import re
from pathlib import Path

import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("run", type=Path)
ap.add_argument("--signal", default="complaint")
a = ap.parse_args()

norm = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()
CLIENT_SIDE = ("client",)   # digest sender labels: Cloudstaff, Cloudstaff staff(?), client, other_external, unknown


def side(frm: str) -> str:
    f = frm.lower()
    if f.startswith("cloudstaff staff"):
        return "cs_staff"
    if f.startswith("cloudstaff"):
        return "cloudstaff"
    return "client" if f.startswith(CLIENT_SIDE) else "other"


idx = pd.read_parquet(a.run / "index.parquet").set_index(["th", "msg_no"])
rows = []
for out in sorted((a.run / "out").glob("b*.jsonl")):
    labs = [json.loads(l) for l in open(out, encoding="utf-8") if l.strip()]
    labs = {int(l["th"]): l for l in labs if a.signal in (l.get("signals") or [])}
    if not labs:
        continue
    # the file the agent read, so the quote's wording (placeholders in b000-b119) matches
    src = next((a.run / d / out.name for d in ("original", "scrubbed", "batches") if (a.run / d / out.name).exists()))
    for line in open(src, encoding="utf-8"):
        if not line.strip():
            continue
        d = json.loads(line)
        th = int(d["th"])
        if th not in labs:
            continue
        msgs = d["messages"]
        if isinstance(msgs, str):
            msgs = ast.literal_eval(msgs)
        # drop the "[... n messages in between not shown]" marker so positions line up with index msg_no
        msgs = [m for m in msgs if m.get("from")]
        q = (labs[th].get("evidence") or {}).get(a.signal) or ""
        hits = [i for i, m in enumerate(msgs) if q and norm(q) in norm(m.get("text", ""))]
        if len(hits) == 1:
            how, pick = "single", hits[0]
        elif hits:
            cl = [i for i in hits if side(msgs[i]["from"]) == "client"]
            how, pick = "multiple", (cl or hits)[0]
        else:
            how, pick = ("no_quote" if not q else "none"), None
        if pick is not None and side(msgs[pick]["from"]) == "cloudstaff":
            # the quote is Cloudstaff acknowledging or relaying the complaint: use the client's latest
            # message before it
            prev = [i for i in range(pick) if side(msgs[i]["from"]) != "cloudstaff"]
            if prev:
                how, pick = "before_cs_reply", prev[-1]
        r = {"batch": out.stem, "th": th, "match": how, "n_hits": len(hits), "n_msgs": len(msgs), "quote": q,
             "sentiment": labs[th].get("client_sentiment"), "topic": labs[th].get("topic"),
             "subtopic": labs[th].get("subtopic")}
        if pick is not None:
            m = msgs[pick]
            # from b279 the staged digest is sorted by UTC time; `n` is the position index.parquet's msg_no uses
            no = m.get("n", pick)
            r.update(msg_no=no, sender_side=side(m["from"]), when=m.get("when"),
                     is_first_client_msg=pick == next((i for i, x in enumerate(msgs)
                                                       if side(x["from"]) == "client"), None))
            if (th, no) in idx.index:
                r.update(mkey=idx.at[(th, no), "mkey"], row=int(idx.at[(th, no), "row"]))
        rows.append(r)

df = pd.DataFrame(rows)
df.to_parquet(a.run / f"{a.signal}_emails.parquet")
n = len(df)
print(f"{a.signal} threads: {n:,}")
for k, v in df.match.value_counts().items():
    print(f"  {k:9} {v:6,}  {v / n:.1%}")
p = df[df.msg_no.notna()]
print(f"placed: {len(p):,} ({len(p) / n:.1%}); linked to an email (mkey): {p.mkey.notna().sum():,}")
print("sender of the placed email:", p.sender_side.value_counts().to_dict())
print(f"placed email is the client's first message in the thread: {p.is_first_client_msg.mean():.1%}")
print(f"position: first message {(p.msg_no == 0).mean():.1%}, median position "
      f"{(p.msg_no / (p.n_msgs - 1).clip(lower=1)).median():.0%} of the way through")
print(f"written to {a.run / f'{a.signal}_emails.parquet'}")
