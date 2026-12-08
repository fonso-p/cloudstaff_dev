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
from thread_sample import validate  # noqa: E402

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
                ok &= not validate(d)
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


def stage_original(run: Path, batches: list[str]) -> None:
    """Copy batches to original/ unchanged except that each `from` gets the sender's email ("<a@b.com>"),
    so agents can name staff_involved by address. The digest's messages line up with index.parquet
    (th, msg_no -> mkey); the "[... N not shown]" marker has an empty `from` and is skipped."""
    import pandas as pd
    from thread_sample import BRIEF_V2_ORIGINAL
    (run / "original").mkdir(exist_ok=True)
    (run / "brief_original.md").write_text(BRIEF_V2_ORIGINAL, encoding="utf-8")
    ix = pd.read_parquet(run / "index.parquet", columns=["th", "msg_no", "mkey"])
    ms = pd.read_parquet(run.parent / "pipeline" / "signals" / "message_signals.parquet", columns=["mkey", "from_email"])
    mail = ms.dropna(subset=["from_email"]).drop_duplicates("mkey").set_index("mkey").from_email
    ix["email"] = ix.mkey.map(mail)
    by_th = {th: list(g.sort_values("msg_no").email) for th, g in ix.groupby("th")}
    keys_by_th = {th: list(g.sort_values("msg_no").mkey) for th, g in ix.groupby("th")}
    from pasted import mark_pasted
    from signals import message_utc
    utc = message_utc(run.parent / "pipeline")
    n = got = pasted = moved = shown_utc = 0
    for b in batches:
        lines = []
        for l in open(run / "batches" / f"{b}.jsonl", encoding="utf-8"):
            if not l.strip():
                continue
            d = json.loads(l)
            em = iter(by_th.get(d["th"], []))
            keys = keys_by_th.get(d["th"], [])
            i = 0
            for m in d["messages"]:
                if not m["from"]:
                    continue
                # times in UTC (from b279): local header times mix the quoters' time zones. `n` is the
                # message's position before sorting, which index.parquet's msg_no refers to
                m["n"] = i
                k = keys[i] if i < len(keys) else None
                i += 1
                if k in utc.index and "time unknown" not in m["when"]:
                    u, approx = utc.at[k, "utc"], utc.at[k, "approx"]
                    m["when"] = f"{u:%Y-%m-%d %H:%M} UTC" + (" (approx.)" if approx else "")
                    m["_t"] = u.value
                    shown_utc += 1
                # Cloudstaff emails pasted or forwarded inside a non-Cloudstaff sender's message (from b279)
                if not m["from"].lower().startswith("cloudstaff"):
                    m["text"], k = mark_pasted(m["text"])
                    pasted += k
                e = next(em, None)
                n += 1
                if isinstance(e, str) and "@" in e:
                    got += 1
                    if e.lower() not in m["from"].lower():
                        m["from"] = f"{m['from']} <{e}>"
            before = [m.get("n") for m in d["messages"]]
            d["messages"] = sort_by_utc(d["messages"])
            moved += before != [m.get("n") for m in d["messages"]]
            lines.append(json.dumps(d, ensure_ascii=False))
        (run / "original" / f"{b}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"staged {len(batches)} batch(es) as original text in original/; sender email on {got:,} of {n:,} messages; "
          f"{pasted:,} pasted Cloudstaff block(s) marked; UTC time on {shown_utc:,} messages; "
          f"{moved:,} thread(s) re-ordered")


def sort_by_utc(msgs: list[dict]) -> list[dict]:
    """Sort a digest's messages by UTC time, separately before and after the "[... N not shown]" marker.
    A message with only a date sorts at the start of that day, or right after the message it followed
    when that one is on the same day."""
    import pandas as pd

    def part(ms: list[dict]) -> list[dict]:
        last, keyed = None, []
        for j, m in enumerate(ms):
            t = m.pop("_t", None)
            if t is None:
                try:
                    day = pd.Timestamp(m.get("when", "")[:10]).value
                except ValueError:
                    day = None
                t = max(x for x in (last, day, -1) if x is not None)
            last = t
            keyed.append((t, j, m))
        return [m for *_, m in sorted(keyed, key=lambda x: (x[0], x[1]))]
    cut = next((j for j, m in enumerate(msgs) if not m.get("from")), None)
    if cut is None:
        return part(msgs)
    return part(msgs[:cut]) + [msgs[cut]] + part(msgs[cut + 1:])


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


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "wave", "prompt", "repair"):
        p = sub.add_parser(name)
        p.add_argument("--run", type=Path, default=RUN)
        if name == "wave":
            p.add_argument("--n", type=int, default=10)
            p.add_argument("--scrub", action="store_true", help="scrub the batches instead (as in waves 1-12)")
        if name == "prompt":
            p.add_argument("--batch", required=True)
    args = ap.parse_args()
    {"status": status, "wave": wave, "prompt": prompt, "repair": repair}[args.cmd](args)


if __name__ == "__main__":
    main()
