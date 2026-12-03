"""Run the full thread-labelling job in waves, and pick it up again in a later session.

The job: every worthwhile thread (catalog.py), labelled by in-session Claude agents with brief v2
(thread_sample.py), on scrubbed text (scrub.py). See FULL_RUN.md for the runbook.

    python full_run.py status [--run <dir>]          what is labelled, scrubbed, waiting; bad files
    python full_run.py wave   [--run <dir>] [--n 10] scrub the next N unlabelled batches and print the
                                                      agent prompts to launch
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

1. Read `brief.md` in that folder. It defines the labels and the exact output format.
2. Read `scrubbed\\{b}.jsonl`: one thread per line, usually 45. Read each thread in full yourself and judge it by its content. Do not write a script or use keyword rules to assign labels.
3. Write your labels to `out\\{b}.jsonl`: one JSON object per input thread, in the same order, with exactly the keys the brief lists. Write the one file directly. Do not leave part files or helper scripts in the folder.
4. Read only those two input files. Do not open other folders or files.

Check before finishing:
- every line parses as JSON
- the line count equals the input's thread count
- each `subtopic` belongs to its topic's list
- each `evidence` key appears in `signals`
- each evidence quote is copied verbatim from the thread

Reply with just the line count and any threads you were unsure about (by th)."""


def batch_state(run: Path) -> dict[str, str]:
    """batch -> done | invalid | scrubbed | waiting."""
    out = {}
    for p in sorted((run / "batches").glob("b*.jsonl")):
        b = p.stem
        o, s = run / "out" / p.name, run / "scrubbed" / p.name
        if o.exists():
            n_in = sum(1 for l in open(s if s.exists() else p, encoding="utf-8") if l.strip())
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
            out[b] = "scrubbed" if s.exists() else "waiting"
    return out


def status(args) -> None:
    st = batch_state(args.run)
    counts = {k: sum(v == k for v in st.values()) for k in ("done", "invalid", "scrubbed", "waiting")}
    print(f"{args.run}\n{len(st)} batches: {counts}")
    for k in ("invalid", "scrubbed"):
        ids = [b for b, v in st.items() if v == k]
        if ids:
            print(f"  {k}: {' '.join(ids)}")
    stray = [p.name for p in (args.run / "out").glob("*") if not re.fullmatch(r"b\d+\.jsonl", p.name)]
    if stray:
        print("  stray files in out/ (part files? merge or delete):", stray)


def wave(args) -> None:
    st = batch_state(args.run)
    # unlabelled first: already-scrubbed ones (a wave that was cut short), then the rest in order
    todo = [b for b, v in st.items() if v in ("scrubbed", "invalid")] + [b for b, v in st.items() if v == "waiting"]
    todo = todo[:args.n]
    if not todo:
        print("nothing left to label")
        return
    need = [b for b in todo if st[b] == "waiting"]
    if need:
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
                src = args.run / "scrubbed" / p.name
                thread = next((l2 for l2 in open(src, encoding="utf-8") if f'"th": {d["th"]},' in l2), "") if src.exists() else ""
                fixed_list = []
                for x in d["staff_involved"]:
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
    print(PROMPT.format(folder=str(args.run), b=args.batch))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "wave", "prompt", "repair"):
        p = sub.add_parser(name)
        p.add_argument("--run", type=Path, default=RUN)
        if name == "wave":
            p.add_argument("--n", type=int, default=10)
        if name == "prompt":
            p.add_argument("--batch", required=True)
    args = ap.parse_args()
    {"status": status, "wave": wave, "prompt": prompt, "repair": repair}[args.cmd](args)


if __name__ == "__main__":
    main()
