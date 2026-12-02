"""Print one rebuilt email thread, oldest message first.

    python data_engineering/hubspot/show_thread.py --messages messages.parquet --thread 1234
    python data_engineering/hubspot/show_thread.py --messages messages.parquet --row 167639   # thread of a sheet row
    python data_engineering/hubspot/show_thread.py --messages messages.parquet --thread 1234 --chars 0   # full text
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

SIG_CUT = re.compile(
    r"(?im)^\s*(--\s*$|best regards|kind regards|warm(est)? regards|regards,|cheers,?\s*$|thanks,?\s*$|"
    r"thank you,?\s*$|many thanks|sent from my|get outlook for)"
)


def tidy(text: str, chars: int) -> str:
    t = re.sub(r"<?https?://\S+>?|\[cid:[^\]]*\]", "", text or "")
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    if chars:
        m = SIG_CUT.search(t)
        if m and m.start() > 40:
            t = t[: m.end()]
        if len(t) > chars:
            t = t[:chars] + " …"
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--messages", type=Path, required=True)
    ap.add_argument("--thread", type=int)
    ap.add_argument("--row", type=int)
    ap.add_argument("--chars", type=int, default=600, help="trim each message (0 = full text)")
    args = ap.parse_args()
    m = pd.read_parquet(args.messages)
    if args.row is not None:
        hit = m[m.row == args.row]
        if hit.empty:
            sys.exit(f"row {args.row} not found")
        args.thread = int(hit.thread_id.iat[0])
    t = m[m.thread_id == args.thread].sort_values(["sent", "pos"], ascending=[True, False])
    print(f"Thread {args.thread}: {len(t)} messages, {t.row.nunique()} logged emails, "
          f"subject: {t.subject.dropna().iloc[0] if t.subject.notna().any() else ''}\n")
    for i, r in enumerate(t.itertuples(), 1):
        who = r.from_email or r.from_name or "(sender unknown)"
        when = f"{r.sent:%a %d %b %Y}" if r.sent_is_date_only else f"{r.sent:%a %d %b %Y %H:%M}"
        if r.sent_is_date_only:
            when += " (log date only)"
        print(f"[{i}] {when} | {r.side} | {who}")
        if isinstance(r.to, str) and r.to:
            print(f"    to: {r.to[:150]}")
        print("    " + tidy(r.text, args.chars).replace("\n", "\n    "))
        print()


if __name__ == "__main__":
    main()
