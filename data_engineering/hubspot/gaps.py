"""Gaps readout: what the HubSpot email analysis cannot see, and the to-do list of unmatched domains.

    python gaps.py --work <pipeline dir> [--run <full_run dir>] [--out <xlsx>]

Writes (default) OneDrive `Hubspot email analysis/Hubspot gaps readout.xlsx`:
  gaps               each known gap: how big, what it affects, how to close it
  unmatched_domains  busiest external domains with no client match. Fill `confirm_shortcode` with a MyStaff
                     shortcode (or NOT_CLIENT); clients.py reads it back. Re-running this script keeps every
                     value already typed there.
  unanswered         client threads with no Cloudstaff reply in the thread, and the follow-up found elsewhere
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import CLOUDSTAFF, FREEMAIL, GAPS_XLSX, NOT_CLIENT, label, load_clients, registrable  # noqa: E402


def unmatched_domains(work: Path, clients: pd.DataFrame, keep: pd.DataFrame | None, top: int) -> pd.DataFrame:
    ms = pd.read_parquet(work / "signals" / "message_signals.parquet",
                         columns=["thread_id", "party", "from_email", "sent", "subject"])
    ms["dom"] = ms.from_email.str.lower().str.split("@").str[-1].map(registrable, na_action="ignore")
    ext = ms[ms.party.eq("other_external") & ms.dom.notna() & ~ms.dom.isin(FREEMAIL | CLOUDSTAFF)]
    g = ext.groupby("dom")
    t = pd.DataFrame({"messages": g.size(), "threads": g.thread_id.nunique(), "senders": g.from_email.nunique(),
                      "first_seen": g.sent.min(), "last_seen": g.sent.max(),
                      "example_subjects": g.subject.agg(lambda s: " | ".join(s.dropna().value_counts().index[:3].str[:80]))})
    t = t.sort_values("messages", ascending=False)
    keep_doms = set(keep.email_domain) if keep is not None else set()
    t = t[t.index.isin(t.index[:top]) | t.index.isin(keep_doms)]
    names = clients.drop_duplicates("shortcode").set_index("shortcode").client_name
    cand = clients.dropna(subset=["dom"])
    keys = {**{label(d): sc for d, sc in zip(cand.dom, cand.shortcode)},
            **{n.lower().replace(" ", "")[:20]: sc for n, sc in zip(clients.client_name.fillna(""), clients.shortcode) if n}}
    sug = []
    for d in t.index:
        best = difflib.get_close_matches(label(d), list(keys), n=1, cutoff=0.6)
        sug.append(keys[best[0]] if best else None)
    t["suggested_shortcode"] = sug
    t["suggested_client"] = t.suggested_shortcode.map(names)
    t = t.reset_index().rename(columns={"dom": "email_domain"})
    # keep what the user typed, including rows for domains that are now matched because of it
    if keep is not None and len(keep):
        typed = keep.set_index("email_domain").confirm_shortcode
        t["confirm_shortcode"] = t.email_domain.map(typed)
        gone = keep[~keep.email_domain.isin(t.email_domain)]
        t = pd.concat([t, gone], ignore_index=True)
    else:
        t["confirm_shortcode"] = None
    t["status"] = t.confirm_shortcode.fillna("").str.strip().str.upper().map(
        lambda s: "to do" if not s else ("not a client" if s == NOT_CLIENT else "confirmed"))
    cols = ["email_domain", "confirm_shortcode", "status", "messages", "threads", "senders", "first_seen", "last_seen",
            "suggested_shortcode", "suggested_client", "example_subjects"]
    return t[cols]


def capped_bodies(body_parquet: Path, near: int = 32_700) -> int:
    """Bodies at Excel's 32,767-character cell limit, counting each _x000D_ line break as one character."""
    import pyarrow.parquet as pq
    n = 0
    for b in pq.ParquetFile(body_parquet).iter_batches(columns=["body"], batch_size=20_000):
        s = b.column(0).to_pandas().dropna()
        n += int((s.str.len() - 6 * s.str.count("_x000D_")).ge(near).sum())
    return n


def digest_stats(run: Path | None) -> dict:
    if not run or not (run / "batches").exists():
        return {}
    n = trunc = msgs = dateonly = 0
    for p in (run / "batches").glob("b*.jsonl"):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            n += 1
            trunc += any("not shown" in m["text"] and not m["from"] for m in d["messages"])
            for m in d["messages"]:
                if m["when"]:
                    msgs += 1
                    dateonly += "time unknown" in m["when"] or m["when"].endswith("00:00")
    return {"threads": n, "truncated": trunc, "messages": msgs, "dateonly": dateonly}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True, help="pipeline dir (steps 1-6 output)")
    ap.add_argument("--run", type=Path, help="full_run dir, for digest stats")
    ap.add_argument("--out", type=Path, default=GAPS_XLSX)
    ap.add_argument("--top", type=int, default=300)
    args = ap.parse_args()
    W = args.work
    clients = load_clients()

    keep = None
    if args.out.exists():
        try:
            keep = pd.read_excel(args.out, sheet_name="unmatched_domains", dtype={"confirm_shortcode": str})
            keep = keep[keep.confirm_shortcode.notna() & keep.confirm_shortcode.astype(str).str.strip().ne("")]
        except ValueError:
            keep = None
    um = unmatched_domains(W, clients, keep, args.top)

    em = pd.read_parquet(W / "email.parquet", columns=["timestamp", "body_chars"])
    sept = em[(em.timestamp >= "2026-09-01") & (em.timestamp < "2026-09-16")]
    ms = pd.read_parquet(W / "signals" / "message_signals.parquet", columns=["party"])
    cat = pd.read_parquet(W / "catalog" / "thread_catalog.parquet")
    un = pd.read_parquet(W / "catalog" / "unanswered.parquet") if (W / "catalog" / "unanswered.parquet").exists() else None
    tl = pd.read_parquet(W / "timeline" / "activities_linked.parquet") if (W / "timeline" / "activities_linked.parquet").exists() else None
    ds = digest_stats(args.run)
    ext_unmatched = int(ms.party.eq("other_external").sum())
    active = clients[clients.is_active].shortcode.nunique()
    covered = cat[cat.worthwhile].client.nunique()

    rows = [
        ("Export window", f"{em.timestamp.min():%d %b %Y} to {em.timestamp.max():%d %b %Y} only",
         "No history before 2026, so no long-run trend per client and few churned clients to learn from.",
         "Re-export earlier years from HubSpot (CSV or API)."),
        ("No email text 1-15 Sep 2026", f"{int(sept.body_chars.isna().sum()):,} of {len(sept):,} emails in that window",
         "Two weeks with no complaints, replies or signals; reply times and counts dip.",
         "Re-export that window from HubSpot."),
        ("Bodies cut at Excel's cell limit", f"{capped_bodies(W / 'email_body.parquet'):,} emails at or near 32,767 characters",
         "The newest message is kept, but older quoted history in long chains is lost.",
         "Export from HubSpot as CSV/API rather than xlsx."),
        ("Bodies that are literally '(blank)'", f"about {int((em.body_chars == 7).sum()):,} emails",
         "No text to analyse for those emails.", "Check in HubSpot whether these had content."),
        ("Times are dates only on HubSpot rows",
         f"{ds['dateonly'] / ds['messages']:.0%} of digest messages have no time" if ds else "about 21% of messages",
         "Message order within a day is uncertain; reply times use quoted header times only.",
         "Digests now show '(time unknown)'. A HubSpot API export has full timestamps."),
        ("Unmatched external domains", f"{ext_unmatched:,} of {len(ms):,} messages ({ext_unmatched / len(ms):.0%}) from senders "
         f"with no client match; {(um.status == 'to do').sum()} busiest domains listed",
         "Threads with no client are never labelled; those clients look quieter than they are.",
         "Fill confirm_shortcode in the unmatched_domains sheet, then re-run signals -> catalog -> "
         "`thread_sample.py prep --all --append`."),
        ("Active clients with no useful thread", f"{active - covered:,} of {active:,} active MyStaff clients",
         "No email signals at all for these clients.", "Partly the unmatched domains above; partly clients that rarely email."),
        ("Client threads with no Cloudstaff reply in the thread",
         f"{len(un):,} threads" + (f"; follow-up found elsewhere for {(un.followup != 'none').mean():.0%}" if un is not None else ""),
         "Answers under another subject, or by call/meeting, are invisible to thread-level reply times.",
         "Now labelled in the full run, with a note on the follow-up found (followup.py)."),
        ("Long threads cut in the digest", f"{ds['truncated']:,} of {ds['threads']:,} labelled threads" if ds else "",
         "The labeller sees the start and end but not the middle.", "Digests keep the first and last messages."),
        ("Offshore staff missing from the roster", f"{int(cat.embedded_guess_msgs.sum()):,} messages from client addresses "
         "with a Cloudstaff-style display name but no StaffCentral match",
         "Shown to the labeller as 'Cloudstaff staff?'.", "Fill missing Customer Issued Email in StaffCentral."),
        ("Calls, meetings, tasks linked to a client",
         ", ".join(f"{e} {r:.0%}" for e, r in tl.client.notna().groupby(tl.event).mean().items()) if tl is not None else "",
         "Most calls are sales prospecting with no client key; activity follow-ups are undercounted.",
         "Log the company / JR number on HubSpot activities."),
        ("No human-checked labels", "0 so far",
         "All accuracy figures compare models with each other.",
         "Fill the validation workbooks (validate.py, complaints validation sample)."),
    ]
    gaps = pd.DataFrame(rows, columns=["gap", "size", "effect", "how to close it"])

    with pd.ExcelWriter(args.out, engine="xlsxwriter") as xw:
        gaps.to_excel(xw, sheet_name="gaps", index=False)
        um.to_excel(xw, sheet_name="unmatched_domains", index=False)
        if un is not None:
            s = un.groupby("followup").agg(threads=("thread_id", "size"), median_days=("same_contact_days", "median"))
            s["share"] = s.threads / s.threads.sum()
            s.reset_index().to_excel(xw, sheet_name="unanswered", index=False)
        wb = xw.book
        wrap = wb.add_format({"text_wrap": True, "valign": "top"})
        xw.sheets["gaps"].set_column("A:A", 34, wrap)
        xw.sheets["gaps"].set_column("B:D", 55, wrap)
        ws = xw.sheets["unmatched_domains"]
        ws.set_column("A:A", 30)
        ws.set_column("B:C", 16)
        ws.set_column("D:H", 11)
        ws.set_column("I:J", 22)
        ws.set_column("K:K", 80)
        ws.freeze_panes(1, 1)
        hl = wb.add_format({"bg_color": "#FFF2CC"})
        ws.conditional_format(1, 1, len(um), 1, {"type": "no_blanks", "format": hl})
        ws.write_comment(0, 1, "Type the MyStaff shortcode, or NOT_CLIENT. Kept when this workbook is regenerated.")
    print(f"wrote {args.out}: {len(gaps)} gaps; {len(um)} domains ({(um.status == 'to do').sum()} to do)")


if __name__ == "__main__":
    main()
