"""CLI: python -m cloudstaff_dev.hubspot_db <command>

    pull --from 2026-01 --to 2026-12 [--kinds email call meeting task note] [--force]
                   skips months already pulled after they ended; logs failures and carries on
    links          full EngagementCompanyAssociations
    companies      Company key columns
    status         months on disk per kind, complete or not, plus logged failures
    sql --kind email    print the query without running it
"""
import argparse
import json
import sys

from . import extract as x


def status() -> None:
    for k in x.KINDS:
        files = sorted(p.stem for p in (x.RAW / k).glob("*.parquet"))
        done = [m for m in files if x.is_complete(k, m)]
        partial = [m for m in files if m not in done]
        print(f"{k:8} {len(done)} complete" + (f" ({done[0]}..{done[-1]})" if done else "")
              + (f", partial: {', '.join(partial)}" if partial else ""))
    if x.MANIFEST.exists():
        errs = [json.loads(l) for l in x.MANIFEST.read_text(encoding="utf-8").splitlines() if '"error"' in l]
        for e in errs[-10:]:
            print("failure:", e)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m cloudstaff_dev.hubspot_db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pull")
    p.add_argument("--from", dest="first", required=True)
    p.add_argument("--to", dest="last", required=True)
    p.add_argument("--kinds", nargs="+", default=list(x.KINDS), choices=list(x.KINDS))
    p.add_argument("--force", action="store_true", help="re-pull months already complete")
    sub.add_parser("links")
    sub.add_parser("companies")
    sub.add_parser("status")
    s = sub.add_parser("sql")
    s.add_argument("--kind", required=True, choices=list(x.KINDS))
    a = ap.parse_args()

    if a.cmd == "sql":
        print(x.month_sql(a.kind))
    elif a.cmd == "status":
        status()
    elif a.cmd == "pull":
        failures = x.pull_range(a.first, a.last, a.kinds, a.force)
        print(f"done; {len(failures)} failure(s)")
        sys.exit(1 if failures else 0)
    else:
        conn = x.connect()
        try:
            print((x.pull_links if a.cmd == "links" else x.pull_companies)(conn), flush=True)
        finally:
            conn.close()


if __name__ == "__main__":
    main()
