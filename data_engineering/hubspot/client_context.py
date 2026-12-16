"""Point-in-time client context from the SC Engagement List: was the company a client on a given date, with
how many seats, for how long, growing or shrinking, and which staff were placed with it.

The SC Engagement List is a cumulative log (one row per engagement, starts from 2014, disengagements every
year), so one file answers for any date from 2021 to its export date. It replaces the MyStaff first / last
dates used by `thread_sample.client_status()`, which cannot tell a client that left and came back.

Cleaning follows the seat-churn notebook (Churn Analysis/stable_seat_churn.ipynb), so seat counts agree:
duplicate Engagement IDs dropped (first kept); internal and test accounts dropped (shortcode starting "CS",
or a client name with cloudstaff / staff pool / internal business / pd training); no shortcode; engagement
status "bench"; no engagement date; disengaged before engaged; status "disengage" with no disengagement date.
A seat = an engagement with start <= date and (no end or end >= date). Category (Engaged / RTG / Hub) is per
person, not per engagement, so every category counts.

Per (client, as_of) — strictly causal by default (`causal=True`, uses only `start <= as_of`):
    active_headcount          seats on that date
    client_status_pit         existing_client   active_headcount > 0
                              former_client     none active now, at least one earlier engagement ended
                              not_yet_staffed   known client, no engagement started on or before as_of
                              unmatched         no client
                              (with `causal=False` / `--retrospective`, splits `not_yet_staffed` into
                              `prospect_at_time` vs `never_staffed`, and `former_client` into
                              `boomerang_inactive` vs `former_client`, using future starts — for offline
                              cohort analysis only, never for ML features or production inference)
    tenure_months             months since the first engagement with start <= as_of (null before it)
    days_to_first_start       NaN in causal mode; populated only with `causal=False` (retrospective)
    months_since_last_end     for former clients: months since the last seat ended before as_of
    headcount_delta_90d/180d  seats now minus seats 90 / 180 days earlier
    spells                    separate client spells started by as_of (a gap of 90+ days with 0 seats ends one)
    capped_at_export          as_of is after the list's export date: everything is as of the export date

    python client_context.py threads [--labels <labels.parquet>] [--out <parquet>]
        context at each labelled thread's first message, and how it compares with labels' client_status
    from client_context import ClientContext; cc = ClientContext(); cc.at(clients, dates); cc.staff_pool(...)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xl import DATA_DIR  # noqa: E402

ENGAGEMENT_XLSX = DATA_DIR / "SC Engagement List2026-11-15 09_48_04.xlsx"
CACHE = DATA_DIR / "Hubspot email analysis" / "work" / "pipeline" / "engagements.parquet"
INTERNAL_NAME = re.compile(r"cloudstaff|staff pool|internal business|pd training", re.I)
SPELL_GAP_DAYS = 90
DAYS_PER_MONTH = 30.4375


def load_engagements(path: Path = ENGAGEMENT_XLSX, cache: Path | None = CACHE, verbose: bool = False) -> pd.DataFrame:
    """Clean external client engagements: engagement_id, client, csid, username, start, end. Cached as parquet
    next to the pipeline (rebuilt when the xlsx is newer)."""
    if cache is not None and cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime:
        e = pd.read_parquet(cache)
        if e.attrs.get("source") == path.name:
            return e
    raw = pd.read_excel(path, dtype=str)
    qa = [("source rows", len(raw))]
    df = raw.copy()
    df["start"] = pd.to_datetime(df["Engagement Date"], errors="coerce")
    df["end"] = pd.to_datetime(df["Disengagement Date"], errors="coerce")
    steps = [
        ("duplicate Engagement ID", lambda d: d["Engagement ID"].duplicated(keep="first")),
        ("internal or test account", lambda d: d.Shortcode.fillna("").str.upper().str.startswith("CS")
         | d["Client Name"].fillna("").str.contains(INTERNAL_NAME)),
        ("no shortcode", lambda d: d.Shortcode.isna()),
        ("status bench", lambda d: d["Engagement Status"].eq("bench")),
        ("no engagement date", lambda d: d.start.isna()),
        ("disengaged before engaged", lambda d: d.end.notna() & (d.end < d.start)),
        ("disengage without date", lambda d: d["Engagement Status"].eq("disengage") & d.end.isna()),
    ]
    for name, f in steps:
        drop = f(df)
        qa.append((name, int(drop.sum())))
        df = df[~drop]
    e = pd.DataFrame({"engagement_id": df["Engagement ID"].values, "client": df.Shortcode.str.upper().values,
                      "csid": df.CSID.values, "username": df.Username.values,
                      "start": df.start.values, "end": df.end.values})
    if verbose:
        for name, n in qa:
            print(f"  {name}: {n:,}")
        print(f"  engagements used: {len(e):,}, clients {e.client.nunique():,}")
    e.attrs["source"] = path.name
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        e.to_parquet(cache)
    return e


class ClientContext:
    def __init__(self, path: Path = ENGAGEMENT_XLSX, cache: Path | None = CACHE):
        self.e = load_engagements(path, cache)
        self.export = pd.Timestamp(re.search(r"(\d{4}-\d{2}-\d{2})", path.name).group(1)) \
            if re.search(r"\d{4}-\d{2}-\d{2}", path.name) else self.e.start.max()
        self.clients = set(self.e.client)

    def headcount(self, q: pd.DataFrame, when: str) -> pd.Series:
        """Seats per query row at q[when] (q: qid, client, <when>)."""
        j = q[["qid", "client", when]].merge(self.e[["client", "start", "end"]], on="client")
        t = j[when]
        on = (j.start <= t) & (j.end.isna() | (j.end >= t))
        return on.groupby(j.qid).sum().reindex(q.qid).fillna(0).astype(int).values

    def at(self, clients: pd.Series, as_of: pd.Series, causal: bool = True) -> pd.DataFrame:
        """Context for each (client, as_of) pair; index follows the inputs.

        When `causal=True` (default), uses strictly `start <= as_of` so no future engagement
        information leaks into ML features, CRM headers, or monthly feature-store rows.
        Set `causal=False` only for retrospective offline cohort analysis.
        """
        t0 = pd.to_datetime(pd.Series(as_of.values))
        t0 = (t0.dt.tz_localize(None) if t0.dt.tz is not None else t0).dt.normalize()
        # after the export the list knows nothing new: use the state on the export date, and flag it
        q = pd.DataFrame({"client": clients.astype("string").str.upper().values, "t": t0.clip(upper=self.export).values})
        q["qid"] = np.arange(len(q))
        q["t90"] = q.t - pd.Timedelta(days=90)
        q["t180"] = q.t - pd.Timedelta(days=180)
        out = pd.DataFrame(index=q.qid)
        out["active_headcount"] = self.headcount(q, "t")
        out["headcount_delta_90d"] = out.active_headcount - self.headcount(q, "t90")
        out["headcount_delta_180d"] = out.active_headcount - self.headcount(q, "t180")
        j = q[["qid", "client", "t"]].merge(self.e[["client", "start", "end"]], on="client")
        before = j[j.start <= j.t]
        first_before = before.groupby("qid").start.min()
        ended = before[before.end.notna() & (before.end < before.t)]
        last_end = ended.groupby("qid").end.max()
        out["first_start"] = first_before.reindex(out.index)
        out["tenure_months"] = ((q.t.values - out.first_start) / pd.Timedelta(days=DAYS_PER_MONTH)).where(out.first_start.notna())
        out["months_since_last_end"] = ((q.t.values - last_end.reindex(out.index)) / pd.Timedelta(days=DAYS_PER_MONTH))
        out["spells"] = before.groupby("qid").apply(self._spells).reindex(out.index).fillna(0).astype(int)
        has_before = out.index.isin(before.qid.unique())
        known = q.client.notna().values
        if causal:
            out["days_to_first_start"] = np.nan
            status = np.select(
                [~known, out.active_headcount.values > 0, has_before],
                ["unmatched", "existing_client", "former_client"],
                "not_yet_staffed")
            out["client_status_pit"] = status
            out.loc[out.client_status_pit != "former_client", "months_since_last_end"] = np.nan
        else:
            first_any = j.groupby("qid").start.min().reindex(out.index)
            later = j[j.start > j.t].groupby("qid").start.min()
            out["days_to_first_start"] = ((first_any - q.t.values).dt.days).where(first_any > q.t.values)
            has_later = out.index.isin(later.index)
            in_list = q.client.isin(self.clients).values
            status = np.select(
                [~known, ~in_list, out.active_headcount.values > 0, ~has_before & has_later, has_before & has_later],
                ["unmatched", "never_staffed", "existing_client", "prospect_at_time", "boomerang_inactive"],
                "former_client")
            out["client_status_pit"] = status
            out.loc[out.client_status_pit != "former_client", "months_since_last_end"] = \
                out.months_since_last_end.where(out.client_status_pit == "boomerang_inactive")
        out["capped_at_export"] = (t0 > self.export).values
        out.index = clients.index
        return out.drop(columns=["first_start"])

    @staticmethod
    def _spells(g: pd.DataFrame) -> int:
        """Client spells by as_of: engagements merged where seats never hit 0 for SPELL_GAP_DAYS or more."""
        g = g.sort_values("start")
        t = g.t.iat[0]
        n, reach = 0, None
        for s, e in zip(g.start, g.end.fillna(t).clip(upper=t)):
            if reach is None or s > reach + pd.Timedelta(days=SPELL_GAP_DAYS):
                n += 1
            reach = e if reach is None else max(reach, e)
        return n

    def staff_pool(self, client: str, as_of, buffer_days: int = 30) -> pd.DataFrame:
        """Staff placed with the client within +-buffer_days of as_of (as staff_mentions.py uses for 2026):
        csid, username, start, end."""
        t = pd.Timestamp(as_of).tz_localize(None) if pd.Timestamp(as_of).tzinfo else pd.Timestamp(as_of)
        b = pd.Timedelta(days=buffer_days)
        e = self.e[self.e.client == str(client).upper()]
        on = (e.start <= t + b) & (e.end.isna() | (e.end >= t - b))
        return e.loc[on, ["csid", "username", "start", "end"]]


def threads_cmd(args) -> None:
    lab = pd.read_parquet(args.labels, columns=["thread_id", "client", "first", "client_status"])
    cc = ClientContext()
    ctx = cc.at(lab.client, lab["first"], causal=not args.retrospective)
    out = pd.concat([lab[["thread_id"]], ctx], axis=1)
    out.to_parquet(args.out)
    mode = "retrospective (NON-CAUSAL)" if args.retrospective else "causal (strict as_of)"
    print(f"{len(out):,} threads [{mode}] -> {args.out}")
    print("client_status_pit:", out.client_status_pit.value_counts().to_dict())
    print("\nMyStaff client_status (rows) vs engagement-list client_status_pit (columns):")
    print(pd.crosstab(lab.client_status, out.client_status_pit).to_string())
    ex = out[out.client_status_pit == "existing_client"]
    print(f"\nexisting clients: seats median {ex.active_headcount.median():.0f} (1 seat {ex.active_headcount.eq(1).mean():.0%}), "
          f"tenure median {ex.tenure_months.median():.0f} months; 90-day seat change: "
          f"down {ex.headcount_delta_90d.lt(0).mean():.0%}, up {ex.headcount_delta_90d.gt(0).mean():.0%}")
    pr = out[out.client_status_pit == "prospect_at_time"]
    if len(pr):
        print(f"prospects: first staff start within 90 days of the thread {pr.days_to_first_start.le(90).mean():.0%} "
              f"(median {pr.days_to_first_start.median():.0f} days)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("threads")
    p.add_argument("--labels", type=Path, default=DATA_DIR / "Hubspot email analysis" / "work" / "full_run" / "labels.parquet")
    p.add_argument("--out", type=Path, default=DATA_DIR / "Hubspot email analysis" / "work" / "full_run" / "client_context.parquet")
    p.add_argument("--retrospective", action="store_true",
                   help="Use future engagement starts to split prospect_at_time / boomerang_inactive (offline cohort analysis only)")
    p = sub.add_parser("clean", help="rebuild the engagement cache and print the cleaning steps")
    a = ap.parse_args()
    if a.cmd == "clean":
        CACHE.unlink(missing_ok=True)
        load_engagements(verbose=True)
        return
    threads_cmd(a)


if __name__ == "__main__":
    main()
