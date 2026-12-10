"""Check that each evidence quote in the full run's out/bNNN.jsonl appears in its thread's digest
(the file the agent read: original/, scrubbed/, else batches/), ignoring case and whitespace. `full_run.py status` does not test this.

Usage: python data_engineering/hubspot/evidence_check.py <full_run> [--from 190] [--to 228]
Prints one line per 10 batches and lists the quotes not found."""
import argparse, json, re
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("run", type=Path)
ap.add_argument("--from", dest="lo", type=int, default=0)
ap.add_argument("--to", dest="hi", type=int, default=999)
a = ap.parse_args()
norm = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()

misses, grand_ok, grand_tot, cok, ctot = [], 0, 0, 0, 0
for w in range(a.lo - a.lo % 10, a.hi + 1, 10):
    tot = ok = 0
    for b in range(max(w, a.lo), min(w + 10, a.hi + 1)):
        out = a.run / "out" / f"b{b:03d}.jsonl"
        if not out.exists():
            continue
        # what the agent read: original/ (from b120), scrubbed/ (b000-b119), else the raw digest
        src = next((a.run / d / f"b{b:03d}.jsonl" for d in ("original", "scrubbed", "batches")
                    if (a.run / d / f"b{b:03d}.jsonl").exists()))
        text, by_n = {}, {}
        for l in open(src, encoding="utf-8"):
            if l.strip():
                d = json.loads(l)
                # the plain text too: in the JSON forms a line break is the two characters "\n", so a
                # quote spanning a line break would not match them
                plain = " ".join([str(d.get("subjects", ""))] + [str(m.get("text", "")) for m in d.get("messages", [])])
                text[int(d["th"])] = " | ".join((norm(plain), norm(json.dumps(d, ensure_ascii=False)), norm(str(d))))
                by_n[int(d["th"])] = {m["n"]: norm(m.get("text", "")) for m in d.get("messages", []) if "n" in m}
        for l in open(out, encoding="utf-8"):
            if not l.strip():
                continue
            o = json.loads(l)
            for k, q in (o.get("evidence") or {}).items():
                if not q:
                    continue
                tot += 1
                if norm(q) in text.get(int(o["th"]), ""):
                    ok += 1
                else:
                    misses.append((f"b{b:03d}", o["th"], k, q))
            # signal_emails (from b369): each quote must be in the message with that n
            for sig, items in (o.get("signal_emails") or {}).items():
                for x in items:
                    ctot += 1
                    msg = by_n.get(int(o["th"]), {}).get(x.get("n"))
                    if msg is not None and norm(x.get("quote", "")) in msg:
                        cok += 1
                    else:
                        misses.append((f"b{b:03d}", o["th"], f"signal_emails {sig} n={x.get('n')}", x.get("quote")))
    if tot:
        print(f"b{w:03d}-b{w + 9:03d}: {ok}/{tot} verbatim")
    grand_ok, grand_tot = grand_ok + ok, grand_tot + tot
print(f"total: {grand_ok}/{grand_tot} verbatim")
if ctot:
    print(f"signal_emails: {cok}/{ctot} quotes found in the message with that n")
for m in misses:
    print("  not found:", *m)
