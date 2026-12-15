"""Full-text labelling: agents read every message of a thread in full (no 600-character cut, no hidden middle),
staged as plain text (one block per thread) so long threads are not cut off on a single line by the agent's
file reader. Folder: full_run/fulltext/ (in/<name>.txt, out/<name>.jsonl, briefs, index.parquet: name, th,
msg_no, mkey; manifest.json: name -> threads).

Kinds (user decisions 2026-12-11):
  group1      already-labelled threads (b000-b368) whose digest hid whole messages: full relabel on the
              current brief (v2.3, with signal_emails for every signal). Batches g001.. (g00/t369: the trial).
  cp          already-labelled complaint or praise threads with 2+ client emails, not in group1: only
              complaint / praise and their signal_emails (every message that complains / praises), on full
              text. Batches c01..
Complaint / praise threads with ONE client email need no agent: that email carries it (see `table`).

  python fulltext.py stage-all --kind group1 [--budget 160000 --max 45]   # writes all batches + manifest
  python fulltext.py status                                              # per kind: staged / done / invalid
  python fulltext.py prompt --name g01
  python fulltext.py check --name g01                                    # schema, order, quotes verbatim
  python fulltext.py compare --name g01                                  # group1 vs the digest labels
  python fulltext.py table                                               # full_run/signal_messages.parquet
  (trial) python fulltext.py stage --name t369 --batch b369 | --group1 --n 10
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from full_run import RUN, enrich_thread  # noqa: E402
from thread_sample import BRIEF_V2_ORIGINAL, SIGNAL_EMAILS_FROM, digest, signal_emails_ok, validate  # noqa: E402

BIG = 10**9
FT = RUN / "fulltext"
KINDS = {"group1": "g", "cp": "c"}
CP = ["complaint", "praise"]   # the signals the cp backfill asks for

PROMPT = """You are labelling email threads for a data-analysis project. Folder (Windows path):
{folder}\\fulltext

1. Read `{brief}` in that folder. It defines the labels and the exact output format.
2. Read `in\\{name}.txt`: {n} threads, each starting with a line "=== THREAD th=<number> ===". Threads can be
   long: read the whole file (in parts if your reader stops early) and every message of each thread yourself,
   and judge each thread by its content. Do not write a script or use keyword rules to assign labels.
3. Write your labels to `out\\{name}.jsonl`: one JSON object per thread, in the same order, with exactly the
   keys the brief lists. Write the one file directly. Do not leave part files or helper scripts in the folder.
4. Read only those two input files. Do not open other folders or files.

Check before finishing:
- every line parses as JSON
- the line count equals the input's thread count ({n})
{checks}
Reply with just the line count and any threads you were unsure about (by th)."""
CHECKS_FULL = """- each `subtopic` belongs to its topic's list
- each `evidence` key appears in `signals`
- each evidence quote is copied verbatim from the thread
- each `signal_emails` key appears in `signals`, and each of its quotes is copied verbatim from the message with that `n`
"""
CHECKS_CP = """- `signal_emails` has an entry for "complaint" exactly when `complaint` is true, and for "praise" exactly
  when `praise` is true
- each `signal_emails` quote is copied verbatim from the message with that `n`
"""

FORMAT = """INPUT FORMAT (this run): the input is a plain-text file, not JSONL. Each thread starts with
"=== THREAD th=<number> ===", then lines "client:", "subjects:" and sometimes "note:", then its messages,
each starting with "--- [<time>] <from> (n=<number>)" followed by the message text. Every message is shown IN
FULL: nothing is cut and no messages are hidden. Copy `th` from the THREAD line. Where the brief below says
"input line", read "thread".

"""


def brief_full() -> str:
    b = BRIEF_V2_ORIGINAL
    for old, new in [("long texts are cut", "shown in full"),
                     ('- Long threads show the first messages and the last ones, with "[... N messages in between not shown]".\n', "")]:
        assert old in b, old
        b = b.replace(old, new)
    return FORMAT + b


def _section(b: str, start: str, end: str) -> str:
    i = b.index(start)
    return b[i:b.index(end, i)]


def brief_cp() -> str:
    """Only complaint / praise and their signal_emails, for threads already labelled with one of them. The
    context and definitions are taken from the main brief, so they stay the same."""
    b = brief_full()
    intro = b[:b.index("Labels: one JSON object per thread")]
    comp = _section(b, "  - complaint: ", "  - escalation_to_management")
    praise = _section(b, "  - praise: ", "  - add_staff")
    se = _section(b, '- "signal_emails": ', '- "reduce_reason"')
    se = se.replace(' Each signal\'s "evidence" quote must come from one of its\n  messages.', "")
    se = se.replace('one entry per signal in "signals"', 'one entry for each of complaint / praise that is true')
    se = se.replace('{} when signals is empty', '{} when both are false')
    return f"""{intro}
Every thread here was labelled earlier as containing a client complaint and/or praise. The earlier labeller
saw only part of each thread. Now you see all of it. Decide whether the thread has a complaint and whether
it has praise, and find EVERY message that shows each.

Definitions, as for this project:
{comp}{praise}
Labels: one JSON object per thread, keys exactly as below.
- "th": copy from the THREAD line
- "complaint": true if the client complains anywhere in the thread, else false (the earlier label may be wrong)
- "praise": true if the client praises Cloudstaff or a staff member anywhere in the thread, else false
{se}- "confidence": 0-1

Write JSONL, one line per thread, same order as the input.
"""

def thread_text(d: dict) -> str:
    out = [f"=== THREAD th={d['th']} ===", f"client: {d.get('client') or ''}", f"subjects: {d.get('subjects') or ''}"]
    if d.get("note"):
        out.append(f"note: {d['note']}")
    for m in d["messages"]:
        out.append(f"--- [{m.get('when') or 'time unknown'}] {m['from']} (n={m.get('n')})")
        out.append(m["text"].strip())
    return "\n".join(out) + "\n"


def headers() -> dict[int, tuple[str, dict]]:
    """th -> (batch, digest line) from full_run/batches."""
    h = {}
    for p in sorted((RUN / "batches").glob("b*.jsonl")):
        for l in open(p, encoding="utf-8"):
            if l.strip():
                d = json.loads(l)
                h[d["th"]] = (p.stem, d)
    return h


def cp_overrides() -> dict[int, dict]:
    """Hand overrides of cp verdicts after a spot-check (fulltext/cp_overrides.json): th -> {signal: bool,
    "reason": ...}. Used by `table` and by thread_sample.py merge, so both drop the same signals."""
    f = FT / "cp_overrides.json"
    return {int(k): v for k, v in json.loads(f.read_text(encoding="utf-8")).items()} if f.exists() else {}


def labels() -> dict[int, dict]:
    """th -> the main run's label record (full_run/out)."""
    old = {}
    for p in (RUN / "out").glob("b*.jsonl"):
        for l in open(p, encoding="utf-8-sig"):
            if l.strip():
                r = json.loads(l)
                old[r["th"]] = r
    return old


def client_counts() -> "pd.Series":
    """th -> number of distinct client messages (pipeline message_signals)."""
    import pandas as pd
    ms = pd.read_parquet(RUN.parent / "pipeline" / "signals" / "message_signals.parquet", columns=["thread_id", "mkey", "party"])
    ms = ms[ms.party.isin(["client", "client?"])].drop_duplicates(["thread_id", "mkey"])
    return ms.groupby("thread_id").size()


def build_texts(ths: list[int], hd: dict) -> dict[int, tuple[str, list[str]]]:
    """th -> (thread text, mkeys by n) for full-text staging."""
    import pandas as pd
    from msg_order import reply_links
    from signals import message_utc
    pipe = RUN.parent / "pipeline"
    ms = pd.read_parquet(pipe / "signals" / "message_signals.parquet")
    ms = ms[ms.thread_id.isin(ths)].copy()
    ms["sent"] = pd.to_datetime(ms.sent)
    ms = ms.sort_values(["thread_id", "sent", "pos"], ascending=[True, True, False])   # as thread_sample.prep
    by = dict(tuple(ms.groupby("thread_id")))
    utc, links = message_utc(pipe), reply_links(pipe)
    out = {}
    for th in ths:
        _, h = hd[th]
        g = by.get(th)
        msgs, pos = digest(g, max_msg=BIG, max_total=BIG) if g is not None else ([], [])
        keys = [g.mkey.iat[p] for p in pos] if g is not None else []
        mails = [g.from_email.iat[p] for p in pos] if g is not None else []
        d = {"th": th, "client": h.get("client"), "subjects": h.get("subjects"), "messages": msgs}
        if h.get("note"):
            d["note"] = h["note"]
        enrich_thread(d, keys, mails, utc, links)
        out[th] = (thread_text(d), keys)
    return out


def write_batch(name: str, ths: list[int], texts: dict) -> int:
    import pandas as pd
    (FT / "in").mkdir(parents=True, exist_ok=True)
    (FT / "out").mkdir(parents=True, exist_ok=True)
    body = "\n".join(texts[th][0] for th in ths)
    (FT / "in" / f"{name}.txt").write_text(body, encoding="utf-8")
    rows = [{"name": name, "th": th, "msg_no": i, "mkey": k} for th in ths for i, k in enumerate(texts[th][1])]
    ix = pd.DataFrame(rows)
    if (FT / "index.parquet").exists():
        old = pd.read_parquet(FT / "index.parquet")
        ix = pd.concat([old[old.name != name], ix], ignore_index=True)
    ix.to_parquet(FT / "index.parquet")
    return len(body)


def write_briefs() -> None:
    FT.mkdir(parents=True, exist_ok=True)
    (FT / "brief_full.md").write_text(brief_full(), encoding="utf-8")
    (FT / "brief_cp.md").write_text(brief_cp(), encoding="utf-8")
    old = FT / "brief_complaints.md"
    if old.exists():
        old.unlink()


def manifest() -> dict:
    p = FT / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def pool(kind: str, hd: dict) -> list[int]:
    """The threads of a backfill kind, in run order."""
    done = {p.stem for p in (RUN / "out").glob("b*.jsonl") if int(p.stem[1:]) < SIGNAL_EMAILS_FROM}
    hidden = {th for th, (b, d) in hd.items() if b in done and any(not m.get("from") for m in d["messages"])}
    if kind == "group1":
        return sorted(hidden, key=lambda t: (hd[t][0], t))
    old = labels()
    n_client = client_counts()
    comp = [th for th, (b, d) in hd.items() if b in done and set(CP) & set(old.get(th, {}).get("signals") or [])]
    return sorted((th for th in comp if th not in hidden and n_client.get(th, 0) >= 2), key=lambda t: (hd[t][0], t))


def stage_all(args) -> None:
    write_briefs()
    hd = headers()
    ths = pool(args.kind, hd)
    print(f"{args.kind}: {len(ths)} threads; building full text...")
    texts = build_texts(ths, hd)
    prefix = KINDS[args.kind]
    batches, cur, size = [], [], 0
    for th in ths:
        n = len(texts[th][0])
        if cur and (size + n > args.budget or len(cur) >= args.max):
            batches.append(cur)
            cur, size = [], 0
        cur.append(th)
        size += n
    if cur:
        batches.append(cur)
    man = {k: v for k, v in manifest().items() if not k.startswith(prefix) or k == "g00"}
    for old in (FT / "in").glob(f"{prefix}*.txt") if (FT / "in").exists() else []:
        if old.stem != "g00" and not (FT / "out" / f"{old.stem}.jsonl").exists():
            old.unlink()      # an earlier staging of this kind, never labelled
    sizes = []
    for i, b in enumerate(batches, start=1):
        name = f"{prefix}{i:02d}" if len(batches) < 100 else f"{prefix}{i:03d}"
        sizes.append(write_batch(name, b, texts))
        man[name] = b
    (FT / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    import statistics
    print(f"staged {len(batches)} {args.kind} batches ({prefix}01..): {len(ths)} threads, {sum(sizes) / 1e6:.1f}M characters, "
          f"median {statistics.median(sizes) / 1e3:.0f}k per batch, threads per batch median {statistics.median(map(len, batches)):.0f}")


def stage(args) -> None:
    """Trial: one named batch (a main-run batch, or a random sample of group1)."""
    import pandas as pd
    write_briefs()
    hd = headers()
    if args.batch:
        ths = [d["th"] for b, d in hd.values() if b == args.batch]
    else:
        ths = list(pd.Series(pool("group1", hd)).sample(args.n, random_state=args.seed))
    chars = write_batch(args.name, ths, build_texts(ths, hd))
    print(f"staged {args.name}: {len(ths)} threads, {chars:,} characters")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def read_in(name: str) -> dict[int, str]:
    txt = (FT / "in" / f"{name}.txt").read_text(encoding="utf-8")
    parts = re.split(r"^=== THREAD th=(\d+) ===$", txt, flags=re.M)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}


def messages_by_n(body: str) -> dict[int, str]:
    parts = re.split(r"^--- \[.*\] .* \(n=(\d+)\)$", body, flags=re.M)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}


def read_out(name: str) -> list[dict]:
    p = FT / "out" / f"{name}.jsonl"
    return [json.loads(l) for l in open(p, encoding="utf-8-sig") if l.strip()]


def check_batch(name: str) -> tuple[str, list[str], int, int]:
    """(state, problems, quotes ok, quotes) for one batch."""
    if not (FT / "out" / f"{name}.jsonl").exists():
        return "staged", [], 0, 0
    ins = read_in(name)
    try:
        recs = read_out(name)
    except json.JSONDecodeError as e:
        return "invalid", [f"JSON: {e}"], 0, 0
    errs = []
    if [r.get("th") for r in recs] != list(ins):
        errs.append(f"th order/count differs: {len(recs)} records for {len(ins)} threads")
    cp = name.startswith("c")
    q = ok = 0
    for r in recs:
        th = r.get("th")
        body = ins.get(th, "")
        if cp:
            sigs = [k for k in CP if r.get(k) is True]
            if set(r) != {"th", *CP, "signal_emails", "confidence"} or not all(isinstance(r.get(k), bool) for k in CP) \
                    or not (signal_emails_ok(r.get("signal_emails"), sigs) or (not sigs and r.get("signal_emails") == {})):
                errs.append(f"th {th}: schema")
        else:
            e = validate(r)
            if e:
                errs.append(f"th {th}: {e}")
            if "praise_target" not in r:
                errs.append(f"th {th}: no praise_target")
            if name.startswith("g") and name != "g00" and "signal_emails" not in r:
                errs.append(f"th {th}: no signal_emails")
            for k, v in (r.get("evidence") or {}).items():
                q += 1
                if norm(v) in norm(body):
                    ok += 1
                else:
                    errs.append(f"th {th}: {k} quote not verbatim: {str(v)[:80]}")
        by_n = messages_by_n(body)
        se = r.get("signal_emails") if isinstance(r.get("signal_emails"), dict) else {}
        for sig, items in se.items():
            for x in items if isinstance(items, list) else []:
                q += 1
                if isinstance(x, dict) and norm(x.get("quote", "")) in norm(by_n.get(x.get("n"), "")):
                    ok += 1
                else:
                    n = x.get("n") if isinstance(x, dict) else x
                    errs.append(f"th {th}: signal_emails {sig} n={n} quote not in that message")
    return ("invalid" if errs else "done"), errs, ok, q


def check(args) -> None:
    state, errs, ok, q = check_batch(args.name)
    print(f"{args.name}: {state}, {ok}/{q} quotes verbatim, {len(errs)} problem(s)")
    for e in errs:
        print("  ", e)


def status(args) -> None:
    man = manifest()
    for kind, prefix in KINDS.items():
        names = sorted(n for n in man if n.startswith(prefix) and n != "g00")
        if not names:
            continue
        st = {n: check_batch(n)[0] for n in names}
        counts = {k: sum(v == k for v in st.values()) for k in ("done", "invalid", "staged")}
        th = sum(len(man[n]) for n in names)
        print(f"{kind}: {len(names)} batches, {th} threads: {counts}")
        nxt = [n for n in names if st[n] != "done"]
        if nxt:
            print(f"  next: {' '.join(nxt[:10])}{' ...' if len(nxt) > 10 else ''}")


def compare(args) -> None:
    """Full-text labels vs the digest labels from the main run, per field, and signal gains/losses."""
    old = labels()
    recs = [r for r in read_out(args.name) if r.get("th") in old]
    print(f"{args.name}: {len(recs)} threads with digest labels")
    if args.name.startswith("c"):
        for k in CP:
            had = [r for r in recs if k in (old[r["th"]].get("signals") or [])]
            kept = [r for r in had if r.get(k)]
            new = [r for r in recs if r.get(k) and r not in had]
            per = sum(len((r.get("signal_emails") or {}).get(k, [])) for r in kept) / max(len(kept), 1)
            print(f"  {k}: confirmed on {len(kept)}/{len(had)}, new on {len(new)}; emails per confirmed thread {per:.2f}")
        return
    for f in ("topic", "subtopic", "stage", "outcome", "client_sentiment", "nature", "reduce_reason"):
        same = sum(old[r["th"]].get(f) == r.get(f) for r in recs)
        print(f"  {f}: same on {same}/{len(recs)}")
    gain, lose = {}, {}
    for r in recs:
        a, b = set(old[r["th"]].get("signals") or []), set(r.get("signals") or [])
        for s in b - a:
            gain.setdefault(s, []).append(r["th"])
        for s in a - b:
            lose.setdefault(s, []).append(r["th"])
    print("  signals added on full text:", {k: v for k, v in sorted(gain.items())})
    print("  signals dropped on full text:", {k: v for k, v in sorted(lose.items())})
    n_old = sum(len(old[r["th"]].get("signals") or []) for r in recs)
    n_new = sum(len(r.get("signals") or []) for r in recs)
    print(f"  signals per thread: digest {n_old / max(len(recs), 1):.2f}, full text {n_new / max(len(recs), 1):.2f}")


def table(args) -> None:
    """One row per (email, signal): the messages that show each signal, from the best source per thread and
    signal: group1 full relabel (all signals) > cp backfill (complaint, praise) > main run from b369 (digest,
    all signals) > for complaint / praise, the only client email of the thread ("single_client_email").
    A signal the full-text pass dropped gets no rows. Writes full_run/signal_messages.parquet (local only:
    mkey holds sender addresses) and prints what is still uncovered."""
    import pandas as pd
    pipe = RUN.parent / "pipeline"
    ms = pd.read_parquet(pipe / "signals" / "message_signals.parquet", columns=["thread_id", "mkey", "party", "row", "sent"])
    ms = ms.drop_duplicates(["thread_id", "mkey"])
    old = labels()
    rows, decided = [], set()          # decided: (th, signal) settled by a source (kept or dropped)
    fix = pd.read_parquet(FT / "index.parquet") if (FT / "index.parquet").exists() else pd.DataFrame(columns=["name", "th", "msg_no", "mkey"])
    fkey = {(r.name, r.th, r.msg_no): r.mkey for r in fix.itertuples()}
    man = manifest()
    dropped = 0
    ov = cp_overrides()
    for prefix, source in (("g", "fulltext_relabel"), ("c", "cp_backfill")):
        for name in sorted(n for n in man if n.startswith(prefix) and n != "g00"):
            if check_batch(name)[0] != "done":
                continue
            for r in read_out(name):
                th = r["th"]
                asked = CP if prefix == "c" else sorted(set(r.get("signals") or []) | set(old.get(th, {}).get("signals") or []))
                for sig in asked:
                    if (th, sig) in decided:
                        continue
                    decided.add((th, sig))
                    items = (r.get("signal_emails") or {}).get(sig, [])
                    if prefix == "c" and ov.get(th, {}).get(sig) is False:
                        items = []          # spot-checked: not this signal (cp_overrides.json)
                    dropped += not items and sig in (old.get(th, {}).get("signals") or [])
                    for x in items:
                        rows.append({"th": th, "signal": sig, "mkey": fkey.get((name, th, x["n"])), "quote": x["quote"], "source": source})
    rix = pd.read_parquet(RUN / "index.parquet", columns=["th", "msg_no", "mkey"])
    rkey = {(r.th, r.msg_no): r.mkey for r in rix.itertuples()}
    for th, r in old.items():
        for sig, items in (r.get("signal_emails") or {}).items():
            if (th, sig) in decided:
                continue
            decided.add((th, sig))
            for x in items:
                rows.append({"th": th, "signal": sig, "mkey": rkey.get((th, x["n"])), "quote": x["quote"], "source": "main_run"})
    cl = ms[ms.party.isin(["client", "client?"])]
    one = cl.groupby("thread_id").filter(lambda g: len(g) == 1).set_index("thread_id")
    missing = {}
    for th, r in old.items():
        for sig in r.get("signals") or []:
            if (th, sig) in decided:
                continue
            if sig in CP and th in one.index:
                decided.add((th, sig))
                rows.append({"th": th, "signal": sig, "mkey": one.at[th, "mkey"], "quote": (r.get("evidence") or {}).get(sig),
                             "source": "single_client_email"})
            else:
                missing[sig] = missing.get(sig, 0) + 1
    t = pd.DataFrame(rows, columns=["th", "signal", "mkey", "quote", "source"])
    info = ms.drop_duplicates("mkey").set_index("mkey")[["row", "sent", "party"]]
    t = t.join(info, on="mkey")
    # Some threads hold the same email twice (e.g. a client copy and an other_external / unknown copy), and
    # agents sometimes quote both. Keep one row per (thread, signal, quote text) unless the copies have
    # different known send times (a real repeat, e.g. two "any update?" chasers).
    n0 = len(t)
    t = t[~(t.mkey.notna() & t.duplicated(["th", "signal", "mkey"]))]
    t["_q"] = t.quote.fillna("").str.lower().str.replace(r"\W+", " ", regex=True).str.strip()
    t["_s"] = pd.to_datetime(t.sent, errors="coerce").dt.floor("min")
    t = t.sort_values("_s", na_position="last")
    known = t[t._s.notna()].drop_duplicates(["th", "signal", "_q", "_s"])
    unknown = t[t._s.isna()]
    unknown = unknown[~unknown.set_index(["th", "signal", "_q"]).index.isin(known.set_index(["th", "signal", "_q"]).index)]
    t = pd.concat([known, unknown.drop_duplicates(["th", "signal", "_q"])]).drop(columns=["_q", "_s"]).sort_values(["th", "signal", "row"])
    print(f"  duplicate email copies removed: {n0 - len(t)}")
    t.to_parquet(RUN / "signal_messages.parquet")
    print(f"signal_messages.parquet: {len(t)} rows (email x signal) in {t.th.nunique()} threads")
    if len(t):
        print("  threads by signal and source:")
        print(t.drop_duplicates(["th", "signal"]).groupby(["signal", "source"]).size().unstack(fill_value=0).to_string())
    print(f"  (thread, signal) pairs still without per-email rows: {sum(missing.values())} {dict(sorted(missing.items()))}")
    print(f"  signals dropped on full text: {dropped}; rows without an mkey: {t.mkey.isna().sum()}")

def prompt(args) -> None:
    n = len(read_in(args.name))
    c = args.name.startswith("c")
    print(PROMPT.format(folder=str(RUN).replace("/", "\\"), name=args.name, n=n,
                        brief="brief_cp.md" if c else "brief_full.md",
                        checks=CHECKS_CP if c else CHECKS_FULL))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["stage", "stage-all", "status", "prompt", "check", "compare", "table"])
    ap.add_argument("--name")
    ap.add_argument("--kind", choices=sorted(KINDS))
    ap.add_argument("--budget", type=int, default=160_000, help="characters per batch (stage-all)")
    ap.add_argument("--max", type=int, default=45, help="threads per batch (stage-all)")
    ap.add_argument("--batch", help="trial: stage a main-run batch (e.g. b369)")
    ap.add_argument("--group1", action="store_true", help="trial: a random sample of group1")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=3)
    args = ap.parse_args()
    {"stage": stage, "stage-all": stage_all, "status": status, "prompt": prompt, "check": check,
     "compare": compare, "table": table}[args.cmd](args)


if __name__ == "__main__":
    main()
