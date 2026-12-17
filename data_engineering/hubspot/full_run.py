"""Run the full thread-labelling job in waves, and pick it up again in a later session.

The job: every worthwhile thread (catalog.py), labelled by in-session Claude agents with brief v2
(thread_sample.py). Waves 1-12 (b000-b119) ran on scrubbed text (scrub.py); from wave 13 on, agents read
the original text from `original/` (user decision 2026-12-04). See FULL_RUN.md for the runbook.

    python full_run.py status [--run <dir>]          what is labelled, staged, waiting; bad files
    python full_run.py wave   [--run <dir>] [--n 10] stage the next N unlabelled batches (original text;
                              [--scrub]               --scrub to scrub them instead) and print the ids
    python full_run.py prompt  --batch b123           the agent prompt for one batch
    python full_run.py repair [--run <dir>]           snap near-miss subtopics to the valid list (logged);
                                                      run before `wave`, which relabels invalid batches
    python full_run.py recheck reasons|praise stage|status|prompt|apply   relabel one field on the
                              [--upto b338] [--batch r00]  reduce_staff (reduce_reason) or praise (praise_target)
                                                      threads labelled before the brief changed (2026-12-10);
                                                      in reasons/ or praise/, applied to out/ with a log.
                                                      `reasons <action>` = `recheck reasons <action>`

<dir> defaults to OneDrive `Hubspot email analysis/work/full_run`. Thread data for scrubbing comes from
the sibling `pipeline/` folder.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "explorer"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xl import DATA_DIR  # noqa: E402
from thread_sample import PRAISE_FROM, SIGNAL_EMAILS_FROM, validate  # noqa: E402

RUN = DATA_DIR / "Hubspot email analysis" / "work" / "full_run"

PROMPT = """You are labelling email threads for a data-analysis project. Folder (Windows path):
{folder}

1. Read `{brief}` in that folder. It defines the labels and the exact output format.
2. Read `{src}\\{b}.jsonl`: one thread per line, usually 45. Read each thread in full yourself and judge it by its content. Do not write a script or use keyword rules to assign labels.
3. Write your labels to `out\\{b}.jsonl`: one JSON object per input thread, in the same order, with exactly the keys the brief lists. Write the one file directly. Do not leave part files or helper scripts in the folder.
4. Read only those two input files. Do not open other folders or files.

Check before finishing:
- every line parses as JSON
- the line count equals the input's thread count
- each `subtopic` belongs to its topic's list
- each `evidence` key appears in `signals`
- each evidence quote is copied verbatim from the thread
- each `signal_emails` key appears in `signals`, and each of its quotes is copied verbatim from the message with that `n`

Reply with just the line count and any threads you were unsure about (by th)."""

# Re-checks (2026-12-10, user decisions): one field relabelled on the threads of b000-b338 that carry a signal,
# blind to the old value, on original text. reasons = reduce_reason on reduce_staff threads (the reason list
# grew); praise = praise_target on praise threads (a new field). See RECHECKS below.
RECHECK_PROMPT = """You are labelling email threads for a data-analysis project. Folder (Windows path):
{folder}\\{dir}

1. Read `brief_{kind}.md` in that folder. It defines the one label and the exact output format.
2. Read `in\\{b}.jsonl`: one thread per line, usually 45. Read each thread in full yourself and judge it by its content. Do not write a script or use keyword rules to assign labels.
3. Write your labels to `out\\{b}.jsonl`: one JSON object per input thread, in the same order, with exactly the keys the brief lists. Write the one file directly. Do not leave part files or helper scripts in the folder.
4. Read only those two input files. Do not open other folders or files.

Check before finishing:
- every line parses as JSON
- the line count equals the input's thread count
- each `{field}` is one of the brief's values{quote_check}

Reply with just the line count and any threads you were unsure about (by th)."""


def staged_file(run: Path, b: str) -> Path | None:
    """What the agent reads for batch b: original/ (from wave 13) or scrubbed/ (waves 1-12), if staged."""
    return next((run / d / f"{b}.jsonl" for d in ("original", "scrubbed") if (run / d / f"{b}.jsonl").exists()), None)


def batch_state(run: Path) -> dict[str, str]:
    """batch -> done | invalid | staged | waiting."""
    out = {}
    for p in sorted((run / "batches").glob("b*.jsonl")):
        b = p.stem
        o, s = run / "out" / p.name, staged_file(run, b) or p
        if o.exists():
            n_in = sum(1 for l in open(s, encoding="utf-8") if l.strip())
            recs = []
            ok = True
            for l in open(o, encoding="utf-8"):
                if not l.strip():
                    continue
                try:
                    d = json.loads(l)
                except json.JSONDecodeError:
                    ok = False
                    break
                recs.append(d)
                # from PRAISE_FROM on, every record must carry praise_target (null when no praise)
                # and from SIGNAL_EMAILS_FROM on, signal_emails ({} when no signals)
                ok &= not validate(d) and (int(b[1:]) < PRAISE_FROM or "praise_target" in d) and (
                    int(b[1:]) < SIGNAL_EMAILS_FROM or "signal_emails" in d)
            ins = [json.loads(l)["th"] for l in open(p, encoding="utf-8") if l.strip()]
            ok &= len(recs) == n_in and [r.get("th") for r in recs] == ins
            out[b] = "done" if ok else "invalid"
        else:
            out[b] = "staged" if s != p else "waiting"
    return out


def status(args) -> None:
    st = batch_state(args.run)
    counts = {k: sum(v == k for v in st.values()) for k in ("done", "invalid", "staged", "waiting")}
    print(f"{args.run}\n{len(st)} batches: {counts}")
    for k in ("invalid", "staged"):
        ids = [b for b, v in st.items() if v == k]
        if ids:
            print(f"  {k}: {' '.join(ids)}")
    stray = [p.name for p in (args.run / "out").glob("*") if not re.fullmatch(r"b\d+\.jsonl", p.name)]
    if stray:
        print("  stray files in out/ (part files? merge or delete):", stray)


def wave(args) -> None:
    st = batch_state(args.run)
    # unlabelled first: already-staged ones (a wave that was cut short), then the rest in order
    todo = [b for b, v in st.items() if v in ("staged", "invalid")] + [b for b, v in st.items() if v == "waiting"]
    todo = todo[:args.n]
    if not todo:
        print("nothing left to label")
        return
    need = [b for b in todo if st[b] == "waiting"]
    if need and not args.scrub:
        stage_original(args.run, need)
    elif need:
        # a local temp folder: OneDrive's sync lock can stop a folder inside it from being deleted
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="wave_in_"))
        for b in need:
            shutil.copy(args.run / "batches" / f"{b}.jsonl", tmp)
        here = Path(__file__).resolve().parent
        subprocess.run([sys.executable, str(here / "scrub.py"), "--threads", str(args.run.parent / "pipeline" / "threads"),
                        "--signals", str(args.run.parent / "pipeline" / "signals"), "--batches", str(tmp),
                        "--out", str(args.run / "scrubbed"), "--check"], check=True)
        shutil.rmtree(tmp, ignore_errors=True)
    for b in todo:
        if st[b] == "invalid":
            (args.run / "out" / f"{b}.jsonl").unlink()   # relabel from scratch
    print("\nwave:", " ".join(todo))
    print("launch one Sonnet agent per batch with `python full_run.py prompt --batch <b>`")


def stage_original(run: Path, batches: list[str], out_dir: Path | None = None) -> None:
    """Copy batches to original/ unchanged except that each `from` gets the sender's email ("<a@b.com>"),
    so agents can name staff_involved by address. The digest's messages line up with index.parquet
    (th, msg_no -> mkey); the "[... N not shown]" marker has an empty `from` and is skipped.
    out_dir: write there instead (the reduce_reason re-check stages b000-b119 this way, so the main run
    keeps reading the scrubbed text those batches were labelled on); the wave brief is then not rewritten."""
    import pandas as pd
    from thread_sample import BRIEF_V2_ORIGINAL
    dest = out_dir or run / "original"
    dest.mkdir(parents=True, exist_ok=True)
    if out_dir is None:
        (run / "brief_original.md").write_text(BRIEF_V2_ORIGINAL, encoding="utf-8")
    ix = pd.read_parquet(run / "index.parquet", columns=["th", "msg_no", "mkey"])
    ms = pd.read_parquet(run.parent / "pipeline" / "signals" / "message_signals.parquet", columns=["mkey", "from_email"])
    mail = ms.dropna(subset=["from_email"]).drop_duplicates("mkey").set_index("mkey").from_email
    ix["email"] = ix.mkey.map(mail)
    by_th = {th: list(g.sort_values("msg_no").email) for th, g in ix.groupby("th")}
    keys_by_th = {th: list(g.sort_values("msg_no").mkey) for th, g in ix.groupby("th")}
    from msg_order import reply_links
    from signals import message_utc
    utc = message_utc(run.parent / "pipeline")
    links = reply_links(run.parent / "pipeline")
    n = got = pasted = moved = shown_utc = 0
    for b in batches:
        lines = []
        for l in open(run / "batches" / f"{b}.jsonl", encoding="utf-8"):
            if not l.strip():
                continue
            d = json.loads(l)
            c = enrich_thread(d, keys_by_th.get(d["th"], []), by_th.get(d["th"], []), utc, links)
            n, got, pasted, moved, shown_utc = n + c[0], got + c[1], pasted + c[2], moved + c[3], shown_utc + c[4]
            lines.append(json.dumps(d, ensure_ascii=False))
        (dest / f"{b}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"staged {len(batches)} batch(es) as original text in {dest.name}/; sender email on {got:,} of {n:,} messages; "
          f"{pasted:,} pasted Cloudstaff block(s) marked; UTC time on {shown_utc:,} messages; "
          f"{moved:,} thread(s) re-ordered")


def enrich_thread(d: dict, keys: list, emails: list, utc, links: dict) -> tuple[int, int, int, int, int]:
    """Stage one digest in place, as from b279/b369: sender email on each `from`, UTC times, pasted
    Cloudstaff blocks marked, `n` = position before sorting (index.parquet's msg_no), messages ordered by
    reply links then time. keys/emails: the digest messages' mkeys and sender addresses, in digest order.
    Returns (messages, with email, pasted blocks, re-ordered 0/1, with UTC time)."""
    from msg_order import sort_digest
    from pasted import mark_pasted
    em = iter(emails)
    n = got = pasted = shown_utc = 0
    i = 0
    for m in d["messages"]:
        if not m["from"]:
            continue
        m["n"] = i
        k = keys[i] if i < len(keys) else None
        i += 1
        m["_key"] = k
        if k in utc.index and "time unknown" not in m["when"]:
            u, approx = utc.at[k, "utc"], utc.at[k, "approx"]
            m["when"] = f"{u:%Y-%m-%d %H:%M} UTC" + (" (approx.)" if approx else "")
            m["_t"] = u.value
            shown_utc += 1
        # Cloudstaff emails pasted or forwarded inside a non-Cloudstaff sender's message (from b279)
        if not m["from"].lower().startswith("cloudstaff"):
            # full-text staging marks the raw text first (fulltext.restore_pasted): don't mark twice
            if "[Pasted Cloudstaff email" in m["text"] or "[This text carries a Cloudstaff signature" in m["text"]:
                pasted += m["text"].count("[Pasted Cloudstaff email") + m["text"].count("[This text carries")
            else:
                m["text"], k2 = mark_pasted(m["text"])
                pasted += k2
        e = next(em, None)
        n += 1
        if isinstance(e, str) and "@" in e:
            got += 1
            if e.lower() not in m["from"].lower():
                m["from"] = f"{m['from']} <{e}>"
    before = [m.get("n") for m in d["messages"]]
    # oldest first: reply links (who quotes whom) first, then UTC time (from b369; b279-b368 by time only)
    d["messages"] = sort_digest(d["messages"], links)
    return n, got, pasted, int(before != [m.get("n") for m in d["messages"]]), shown_utc


def repair(args) -> None:
    """Fix the one cheap error in place: a subtopic that is a near-miss of its topic's list ("check_in" for
    "check_in_or_review") is snapped to the closest valid one, else "other". Every change is logged to
    repairs.log. Any other error leaves the record as it is (the batch is then relabelled by `wave`)."""
    import difflib
    from thread_sample import SUBTOPICS
    log = open(args.run / "repairs.log", "a", encoding="utf-8")
    fixed = 0
    for p in sorted((args.run / "out").glob("b*.jsonl")):
        lines, changed = [], False
        for l in open(p, encoding="utf-8"):
            if not l.strip():
                continue
            d = json.loads(l)
            errs = validate(d)
            if "staff_involved" in errs and isinstance(d.get("staff_involved"), list):
                # close a truncated tag ("<CS_PERSON_1"), drop generic tags ("<CS_PERSON>", which the brief says to leave out)
                from thread_sample import PLACEHOLDER
                src = staged_file(args.run, p.stem)
                thread = next((l2 for l2 in open(src, encoding="utf-8") if f'"th": {d["th"]},' in l2), "") if src else ""
                fixed_list = []
                for x in d["staff_involved"]:
                    if isinstance(x, str) and not x.startswith("<") and 0 < len(x.strip()) <= 80:
                        fixed_list.append(x)     # an email or name (original-text waves): keep
                        continue
                    x2 = x + ">" if isinstance(x, str) and not x.endswith(">") else x
                    # keep a closed tag only if it really occurs in the thread (a cut "<CS_PERSON_1" could be _1013)
                    if isinstance(x2, str) and PLACEHOLDER.fullmatch(x2) and x2 in thread and x2 not in fixed_list:
                        fixed_list.append(x2)
                log.write(f"{p.stem}\t{d['th']}\tstaff_involved\t{d['staff_involved']} -> {fixed_list}\n")
                d["staff_involved"], changed = fixed_list, True
                fixed += 1
                errs = validate(d)
            if errs == ["subtopic"]:
                opts = SUBTOPICS[d["topic"]]
                new = (difflib.get_close_matches(str(d["subtopic"]), opts, n=1, cutoff=0.5) or ["other"])[0]
                log.write(f"{p.stem}\t{d['th']}\t{d['topic']}\t{d['subtopic']} -> {new}\n")
                d["subtopic"], changed = new, True
                fixed += 1
            lines.append(json.dumps(d, ensure_ascii=False))
        if changed:
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"repaired {fixed} subtopic(s); see repairs.log")


def prompt(args) -> None:
    src = staged_file(args.run, args.batch)
    sub = src.parent.name if src else "original"
    print(PROMPT.format(folder=str(args.run), b=args.batch, src=sub,
                        brief="brief_original.md" if sub == "original" else "brief.md"))


_CONTEXT = """Cloudstaff places offshore staff (mostly in the Philippines) with client businesses. Each input line is ONE
email thread rebuilt from logged emails: `messages` lists the messages with who wrote each one (`from`) and
the text. Some threads have a "note" about what happened outside the thread. Ignore any `n` field.

- `from` shows the sender's display name and, when logged, their email address in <...>. Times are UTC
  ("(approx.)" where the sender's time zone was guessed).
- Text inside a "[Pasted Cloudstaff email ...]" or "[This text carries a Cloudstaff signature ...]" marker
  was written by Cloudstaff, not by the sender. Never take it as the client's words."""


def reason_brief() -> str:
    from thread_sample import REDUCE_REASON_TEXT, REDUCE_REASONS
    return f"""# Brief: why is the client reducing staff? (re-check, 2026-12-10)

{_CONTEXT}

Every thread here was already judged to show reduce_staff: the client ends, cuts or will not replace staff,
or ends / will not renew the contract, so headcount goes down. Do not re-judge that. Your only job is to say
WHY, from what the thread says.

Output: one JSON object per input thread, one per line, in the input order, with exactly these keys:
- "th": copied from the input
- "reduce_reason": one of {REDUCE_REASONS}.
  The client's own stated reason wins. If several are given, pick the one the client gives as the main
  reason. Use resigned_not_replaced only when no other reason is given, and not_stated only when the thread
  gives no reason at all. A bare "business reasons" or "business decision" (or that tick-box on a
  disengagement form) with nothing more is not_stated. staff_performance is about the staff member's own work; unhappiness with
  Cloudstaff itself (service, support, billing, contract terms) is service_or_billing_dissatisfaction.
{REDUCE_REASON_TEXT}
- "reason_quote": a short quote (max 20 words) copied verbatim from the thread that shows the reason; null
  only when reduce_reason is not_stated
- "confidence": 0-1
"""


def praise_brief() -> str:
    from thread_sample import PRAISE_TARGETS
    return f"""# Brief: who is the client praising? (re-check, 2026-12-10)

{_CONTEXT}

Every thread here was already judged to show praise: the client praises Cloudstaff or a staff member. Do not
re-judge that. Your only job is to say WHO is praised, from what the thread says.

Output: one JSON object per input thread, one per line, in the input order, with exactly these keys:
- "th": copied from the input
- "praise_target": one of {PRAISE_TARGETS}
  - staff: the offshore staff member(s) placed with the client: their work, attitude, progress. This includes
    a client recognising a staff member's hard work when approving a pay rise or bonus
  - cloudstaff: Cloudstaff itself: the account manager, recruiter, IT, HR, billing or the service as a whole
  - both: the thread praises a staff member and Cloudstaff
- "confidence": 0-1
"""


# kind -> how one re-check works. prefix: its batch ids (r00, p00, ...); quote: a key whose text must be found
# verbatim in the thread (None: no quote asked); null_ok: the value for which the quote may be null
RECHECKS = {
    "reasons": {"dir": "reasons", "signal": "reduce_staff", "field": "reduce_reason", "prefix": "r",
                "keys": ["th", "reduce_reason", "reason_quote", "confidence"], "quote": "reason_quote",
                "null_ok": "not_stated", "brief": reason_brief, "values": "REDUCE_REASONS"},
    "praise": {"dir": "praise", "signal": "praise", "field": "praise_target", "prefix": "p",
               "keys": ["th", "praise_target", "confidence"], "quote": None, "null_ok": None,
               "brief": praise_brief, "values": "PRAISE_TARGETS"},
}


def _values(spec) -> list[str]:
    import thread_sample
    return getattr(thread_sample, spec["values"])


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _thread_text(line: str) -> str:
    """Raw JSON line plus its decoded message texts, whitespace-normalised, for verbatim quote checks."""
    d = json.loads(line)
    parts = [line] + [str(m.get("text", "")) for m in d.get("messages", [])] + [str(d.get("note") or "")]
    return _norm(" \n ".join(parts))


def recheck(args) -> None:
    spec = RECHECKS[args.kind]
    rd = args.run / spec["dir"]
    {"stage": recheck_stage, "status": recheck_status, "prompt": recheck_prompt,
     "apply": recheck_apply}[args.action](args, spec, rd)


def recheck_stage(args, spec, rd: Path) -> None:
    if (rd / "manifest.json").exists() and not args.force:
        sys.exit(f"{rd} is already staged (use --force to rebuild it, which drops nothing in out/)")
    hi = int(args.upto.lstrip("b"))
    # original text for every thread (user decision 2026-12-10): batches labelled on scrubbed text
    # (b000-b119) are staged as original text into <dir>/src/, leaving the main run's files alone
    done = [p.stem for p in sorted((args.run / "out").glob("b*.jsonl")) if int(p.stem[1:]) <= hi]
    scrubbed = [b for b in done if staged_file(args.run, b).parent.name == "scrubbed"]
    if scrubbed:
        stage_original(args.run, scrubbed, out_dir=rd / "src")
    old_in = {p.stem: p.read_text(encoding="utf-8") for p in (rd / "in").glob(f"{spec['prefix']}*.jsonl")}
    items = []   # (source batch, thread line)
    for b in done:
        p = args.run / "out" / f"{b}.jsonl"
        src = rd / "src" / p.name if b in scrubbed else staged_file(args.run, b)
        lines = {json.loads(l)["th"]: l.rstrip("\n") for l in open(src, encoding="utf-8") if l.strip()}
        for l in open(p, encoding="utf-8"):
            if l.strip():
                d = json.loads(l)
                if spec["signal"] in (d.get("signals") or []):
                    items.append((b, lines[d["th"]]))
    (rd / "in").mkdir(parents=True, exist_ok=True)
    (rd / "out").mkdir(exist_ok=True)
    manifest = {}
    for i in range(0, len(items), 45):
        r = f"{spec['prefix']}{i // 45:02d}"
        chunk = items[i:i + 45]
        (rd / "in" / f"{r}.jsonl").write_text("\n".join(l for _, l in chunk) + "\n", encoding="utf-8")
        for b, l in chunk:
            manifest[str(json.loads(l)["th"])] = {"batch": b, "r": r}
    (rd / "manifest.json").write_text(json.dumps({"upto": args.upto, "threads": manifest}, indent=1), encoding="utf-8")
    (rd / f"brief_{args.kind}.md").write_text(spec["brief"](), encoding="utf-8")
    n_r = (len(items) + 44) // 45
    print(f"staged {len(items)} {spec['signal']} threads from b000-{args.upto} in {n_r} batches "
          f"({spec['prefix']}00-{spec['prefix']}{n_r - 1:02d})")
    # a batch whose input changed must be relabelled: its old output is kept in out_scrubbed/ for comparison
    for r, txt in sorted(old_in.items()):
        o = rd / "out" / f"{r}.jsonl"
        if o.exists() and (rd / "in" / f"{r}.jsonl").read_text(encoding="utf-8") != txt:
            (rd / "out_scrubbed").mkdir(exist_ok=True)
            shutil.move(str(o), str(rd / "out_scrubbed" / o.name))
            print(f"  {r}: input changed; old output moved to out_scrubbed/, relabel it")


def _recheck_check(spec, rd: Path, r: str) -> tuple[str, list[str]]:
    """done | invalid | waiting, plus notes (schema errors, or quotes not found verbatim)."""
    values, keys, f, q = _values(spec), spec["keys"], spec["field"], spec["quote"]
    o = rd / "out" / f"{r}.jsonl"
    if not o.exists():
        return "waiting", []
    ins = [l for l in open(rd / "in" / f"{r}.jsonl", encoding="utf-8") if l.strip()]
    texts = {json.loads(l)["th"]: _thread_text(l) for l in ins}
    errs, recs = [], []
    for l in open(o, encoding="utf-8-sig"):   # agents writing from PowerShell 5.1 can add a BOM
        if not l.strip():
            continue
        try:
            recs.append(json.loads(l))
        except json.JSONDecodeError:
            return "invalid", ["a line does not parse"]
    if [d.get("th") for d in recs] != list(texts):
        return "invalid", ["th order or count differs from the input"]
    misses = []
    for d in recs:
        if set(d) != set(keys):
            errs.append(f"th {d['th']}: keys {sorted(set(d) ^ set(keys))}")
        elif d[f] not in values:
            errs.append(f"th {d['th']}: {f} {d[f]!r}")
        elif q and d[q] is None and d[f] != spec["null_ok"]:
            errs.append(f"th {d['th']}: {q} missing")
        elif q and d[q] and _norm(d[q]) not in texts[d["th"]]:
            misses.append(f"th {d['th']}: quote not found verbatim")
    return ("invalid" if errs else "done"), errs + misses


def recheck_status(args, spec, rd: Path) -> None:
    rs = sorted(p.stem for p in (rd / "in").glob(f"{spec['prefix']}*.jsonl"))
    st = {r: _recheck_check(spec, rd, r) for r in rs}
    counts = {k: sum(v[0] == k for v in st.values()) for k in ("done", "invalid", "waiting")}
    print(f"{rd}\n{len(rs)} {args.kind} batches: {counts}")
    for r, (s, notes) in st.items():
        for n in notes:
            print(f"  {r} ({s}): {n}")
    stray = [p.name for p in (rd / "out").glob("*") if not re.fullmatch(rf"{spec['prefix']}\d+\.jsonl", p.name)]
    if stray:
        print(f"  stray files in {spec['dir']}/out/:", stray)


def recheck_prompt(args, spec, rd: Path) -> None:
    qc = f"\n- each `{spec['quote']}` is copied verbatim from the thread (null only for {spec['null_ok']})" if spec["quote"] else ""
    print(RECHECK_PROMPT.format(folder=str(args.run), dir=spec["dir"], kind=args.kind, b=args.batch,
                                field=spec["field"], quote_check=qc))


def recheck_apply(args, spec, rd: Path) -> None:
    """Write the re-checked values into out/bNNN.jsonl. Every change is logged (old -> new) to <kind>.log
    so the earlier values can be put back. Only batches that pass the check are applied."""
    f, sig = spec["field"], spec["signal"]
    man = json.loads((rd / "manifest.json").read_text(encoding="utf-8"))["threads"]
    new = {}
    for p in sorted((rd / "out").glob(f"{spec['prefix']}*.jsonl")):
        if _recheck_check(spec, rd, p.stem)[0] == "done":
            for l in open(p, encoding="utf-8-sig"):
                if l.strip():
                    d = json.loads(l)
                    new[str(d["th"])] = d[f]
    by_batch: dict[str, dict] = {}
    for th, v in new.items():
        by_batch.setdefault(man[th]["batch"], {})[int(th)] = v
    log = open(rd / f"{args.kind}.log", "a", encoding="utf-8")
    changed = same = 0
    for b, upd in sorted(by_batch.items()):
        p = args.run / "out" / f"{b}.jsonl"
        lines = []
        for l in open(p, encoding="utf-8"):
            if not l.strip():
                continue
            d = json.loads(l)
            if d["th"] in upd and sig in (d.get("signals") or []):
                if d.get(f) != upd[d["th"]]:
                    log.write(f"{b}\t{d['th']}\t{d.get(f)} -> {upd[d['th']]}\n")
                    d[f] = upd[d["th"]]
                    changed += 1
                else:
                    same += 1
            lines.append(json.dumps(d, ensure_ascii=False))
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"applied {len(new)} of {len(man)} re-checked {f}: {changed} changed, {same} unchanged; see {args.kind}.log")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "wave", "prompt", "repair", "recheck", "reasons"):
        p = sub.add_parser(name)
        p.add_argument("--run", type=Path, default=RUN)
        if name == "wave":
            p.add_argument("--n", type=int, default=10)
            p.add_argument("--scrub", action="store_true", help="scrub the batches instead (as in waves 1-12)")
        if name == "prompt":
            p.add_argument("--batch", required=True)
        if name in ("recheck", "reasons"):
            if name == "recheck":
                p.add_argument("kind", choices=sorted(RECHECKS))
            p.add_argument("action", choices=["stage", "status", "prompt", "apply"])
            p.add_argument("--upto", default="b338", help="last batch labelled before the change")
            p.add_argument("--batch", help="for prompt: r00 / p00, ...")
            p.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.cmd == "reasons":          # the older spelling of `recheck reasons`
        args.cmd, args.kind = "recheck", "reasons"
    {"status": status, "wave": wave, "prompt": prompt, "repair": repair, "recheck": recheck}[args.cmd](args)

if __name__ == "__main__":
    main()
