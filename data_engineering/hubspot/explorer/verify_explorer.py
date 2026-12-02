"""Recompute the explorer's headline numbers (default filters: all regions, all months) in pandas,
to compare with what the page shows on the Overview.

    python verify_explorer.py explorer.json
"""

import json
import sys

import pandas as pd

d = json.load(open(sys.argv[1], encoding="utf-8"))
months = d["meta"]["months"]
r = pd.DataFrame({k: v for k, v in d["replies"].items() if k != "repliers"})
r = r[r.month.between(months[0], months[-1])]
c = pd.DataFrame(d["complaints"])
c = c[c.month.between(months[0], months[-1])]


def h(v):
    return f"{v:.1f} h"


print(f"timed replies: {len(r):,}")
print(f"median reply (all): {h(r.h.median())}   mean: {h(r.h.mean())}")
print(f"replied within 4 h: {(r.h <= 4).mean():.1%}   within 24 h: {(r.h <= 24).mean():.1%}")
print(f"median reply after complaint (exact pairs): {h(r[r.ac == 1].h.median())}  n={int((r.ac == 1).sum()):,}  mean {h(r[r.ac == 1].h.mean())}")
print(f"median reply to other client emails: {h(r[r.ac == 0].h.median())}  n={int((r.ac == 0).sum()):,}")
print(f"complaints: {len(c):,}  clients {c.client.nunique():,}  high {int((c.severity == 'high').sum()):,}  churn {int(c.churn.sum()):,}")
eh = c.email_h
print(f"complaints answered by email within 24 h: {(eh <= 24).sum() / len(c):.1%}  no email reply: {int(eh.isna().sum()):,}")
cm = ((c.call_days.notna() & (c.call_days <= 7)) | (c.meet_days.notna() & (c.meet_days <= 7))).sum()
print(f"call or meeting within 7 days: {cm / len(c):.1%}")
print("first response:", c["first"].value_counts().to_dict())
