"""HubSpot labeller: a local page for hand-labelling the HubSpot email analysis datasets.

    python labeler.py                       start it and open the page (or double-click "Label HubSpot data.cmd")
    python labeler.py status                progress per dataset, and copy any waiting labels into the workbooks
    python labeler.py make-threads --name "Competitor flags" --signal competitor_or_insourcing --threads 22129 133535
                                            a review workbook for any full-run threads (run again to add threads)

The page runs on this computer only (127.0.0.1); no email text leaves it. Labels are saved as you go in
OneDrive `Hubspot email analysis/labels/` and copied into each workbook's own label columns (see store.py).
Which datasets it offers, and how to add one: datasets.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from datasets import HUB, MESSAGES, RUN, SPEC_SHEET, all_specs  # noqa: E402
from store import Dataset  # noqa: E402

DATASETS: dict[str, Dataset] = {}
THREAD_INDEX: dict[int, Path] = {}
INDEX_LOCK = threading.Lock()


def load_datasets() -> None:
    for spec in all_specs():
        if spec["id"] not in DATASETS:
            DATASETS[spec["id"]] = Dataset(spec)
    for d in DATASETS.values():
        d.refresh()


# ---------------------------------------------------------------------- whole threads
MSGS = {}
PARTY = {"client": "client", "cloudstaff": "Cloudstaff", "cs_staff": "Cloudstaff staff", "other_external": "other external",
         "unknown": "unknown sender", "freemail": "personal email", "system": "system"}


def whole_thread(th: int, mark: str = "") -> str | None:
    """Every message of the thread, untrimmed, oldest first, each with only its own new words (quoted history
    stripped), from the pipeline's message_signals.parquet. The message with key `mark` is flagged with ▶.
    Falls back to the LLM run's digest when that file is missing."""
    import pandas as pd
    with INDEX_LOCK:
        if not MSGS and MESSAGES.exists():
            m = pd.read_parquet(MESSAGES, columns=["thread_id", "pos", "mkey", "sent", "sent_is_date_only", "party",
                                                   "from_name", "from_email", "subject", "own"])
            m = m.sort_values(["thread_id", "pos"]).reset_index(drop=True)
            MSGS["df"], MSGS["ix"] = m, m.groupby("thread_id").indices
    if not MSGS:
        return thread_digest(th)
    ix = MSGS["ix"].get(th)
    if ix is None:
        return None
    g = MSGS["df"].iloc[ix]
    subjects = " | ".join(dict.fromkeys(s for s in g.subject.fillna("") if s))
    out = [f"SUBJECT: {subjects}\nMESSAGES: {len(g)}\n"]
    for r in g.itertuples():
        if pd.isna(r.sent):
            when = "(time unknown)"
        else:
            when = r.sent.strftime("%Y-%m-%d") + (" (time unknown)" if r.sent_is_date_only else r.sent.strftime(" %H:%M"))
        name = next((s for s in (r.from_name, r.from_email) if isinstance(s, str) and s.strip()), "")
        who = PARTY.get(r.party, r.party) + (f" ({name})" if name else "")
        text = (r.own if isinstance(r.own, str) else "").strip() or "(no new text: only quotes earlier messages)"
        out.append(f"[{when}] {'▶ ' if mark and r.mkey == mark else ''}{who}\n{text}")
    return "\n\n".join(out)


def thread_digest(th: int) -> str | None:
    """The thread as the LLM run saw it (unscrubbed digest from full_run/batches), in validate.py's text format."""
    with INDEX_LOCK:
        if not THREAD_INDEX:
            for p in sorted((RUN / "batches").glob("b*.jsonl")):
                for line in open(p, encoding="utf-8"):
                    i = line.find('"th":')
                    if i >= 0:
                        THREAD_INDEX[int(line[i + 5:].split(",", 1)[0].strip().strip('"'))] = p
    p = THREAD_INDEX.get(th)
    if not p:
        return None
    for line in open(p, encoding="utf-8"):
        d = json.loads(line)
        if int(d["th"]) == th:
            return digest_text(d)
    return None


def digest_text(d: dict) -> str:
    head = f"SUBJECT: {d['subjects']}\n" + (f"NOTE: {d['note']}\n" if d.get("note") else "")
    body = "\n\n".join(f"[{m['when']}] {m['from']}\n{m['text']}" if m["when"] else m["text"] for m in d["messages"])
    return head + "\n" + body


# ---------------------------------------------------------------------- web server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def send(self, obj, status: int = 200, ctype: str = "application/json") -> None:
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ("/", "/index.html"):
                return self.send((HERE / "app.html").read_bytes(), ctype="text/html")
            if u.path == "/api/ping":
                return self.send({"app": "hubspot-labeller"})
            if u.path == "/api/datasets":
                if q.get("rescan"):
                    load_datasets()
                for d in DATASETS.values():
                    d.refresh()
                return self.send({"datasets": [d.summary() for d in DATASETS.values()], "labels_dir": str(HUB / "labels")})
            if u.path == "/api/dataset":
                d = DATASETS[q["id"]]
                d.refresh()
                with d.lock:
                    rows = [{"key": r["_key"], "data": r, **d.row_state(r["_key"])} for r in d.rows]
                    spec = {k: v for k, v in d.spec.items()}
                return self.send({"spec": spec, "rows": rows, "summary": d.summary()})
            if u.path == "/api/status":
                return self.send({d.id: {k: v for k, v in d.summary().items() if k in
                                         ("sync", "sync_msg", "last_copy", "total", "done", "skipped", "todo")}
                                  for d in DATASETS.values()})
            if u.path == "/api/thread":
                txt = whole_thread(int(float(q["th"])), q.get("mark", ""))
                return self.send({"text": txt})
            return self.send({"error": "not found"}, 404)
        except KeyError as e:
            return self.send({"error": f"unknown {e}"}, 404)
        except Exception as e:
            return self.send({"error": str(e)}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        try:
            if u.path == "/api/label":
                d = DATASETS[body["id"]]
                st = d.save_label(body["key"], body.get("values", {}), body.get("skipped", False))
                return self.send({"row": st, "summary": d.summary()})
            if u.path == "/api/sync":
                for d in DATASETS.values():
                    d.copy_to_excel()
                return self.send({d.id: d.summary() for d in DATASETS.values()})
            return self.send({"error": "not found"}, 404)
        except Exception as e:
            return self.send({"error": str(e)}, 500)


def copier() -> None:
    """Copy labels into the workbooks a few seconds after the last answer, and keep retrying while Excel has one open."""
    while True:
        time.sleep(2)
        for d in list(DATASETS.values()):
            if d.sync in ("pending", "excel_open") and time.time() - d.last_change > 3:
                try:
                    d.copy_to_excel()
                except Exception as e:
                    d.sync, d.sync_msg = "error", str(e)


def already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return json.load(r).get("app") == "hubspot-labeller"
    except Exception:
        return False


def serve(args) -> None:
    url = f"http://127.0.0.1:{args.port}/"
    if already_running(args.port):
        print(f"Already running: opening {url}")
        webbrowser.open(url)
        return
    print("Reading the workbooks...")
    load_datasets()
    for d in DATASETS.values():
        p = d.progress()
        state = f"{p['done']}/{p['total']} done" if d.path.exists() else "not created yet"
        print(f"  {d.spec['title']:28} {state}")
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=copier, daemon=True).start()
    print(f"\nLabeller running at {url}\nKeep this window open while you label; close it (or Ctrl+C) when you're done.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("Copying any waiting labels into the workbooks...")
        for d in DATASETS.values():
            d.copy_to_excel()
            if d.sync == "excel_open":
                print(f"  {d.path.name}: open in Excel, copied next time")


def status(args) -> None:
    load_datasets()
    for d in DATASETS.values():
        d.copy_to_excel()
        s = d.summary()
        state = "not created yet" if not s["exists"] else (
            f"{s['done']}/{s['total']} done, {s['skipped']} skipped, {s['todo']} to do"
            + (f", {s['orphans']} labels for rows no longer in the sheet" if s["orphans"] else ""))
        print(f"{s['title']:28} {state}{'  [' + s['sync_msg'] + ']' if s['sync_msg'] else ''}")


# ---------------------------------------------------------------------- new review workbooks
def make_threads(args) -> None:
    """A review workbook for a list of full-run threads, with the LLM's evidence for the chosen signals shown."""
    import pandas as pd

    ids = {int(t) for t in args.threads}
    if args.from_csv:
        ids |= {int(t) for t in pd.read_csv(args.from_csv).th}
    out = HUB / f"Thread review - {args.name}.xlsx"
    old = pd.read_excel(out, sheet_name="review", dtype=str) if out.exists() else None
    if old is not None:
        ids -= {int(float(t)) for t in old.th}
    labels, texts = {}, {}
    for p in sorted((RUN / "out").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            if int(d["th"]) in ids:
                labels[int(d["th"])] = (p.stem, d)
    for p in sorted((RUN / "batches").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            if int(d["th"]) in ids:
                texts[int(d["th"])] = (d.get("client", ""), digest_text(d))
    missing = sorted(ids - set(texts))
    if missing:
        print(f"not in the full run, left out: {missing}")
    sig_cols = [f"{s} (Y/N/unsure)" for s in args.signal]
    rows = []
    for th in sorted(set(texts)):
        b, lab = labels.get(th, ("", {}))
        ev = lab.get("evidence") or {}
        rows.append({"th": th, "batch": b, "client": texts[th][0],
                     "model_signals": "; ".join(lab.get("signals") or []),
                     "model_evidence": "\n".join(f"{s}: {ev[s]}" for s in args.signal if ev.get(s)) or
                                       "\n".join(f"{k}: {v}" for k, v in ev.items()),
                     "model_summary": lab.get("summary", ""), "thread": texts[th][1][:32000],
                     **{c: "" for c in sig_cols}, "note": ""})
    new = pd.DataFrame(rows)
    sheet = pd.concat([old, new.astype(str).replace("", None)], ignore_index=True) if old is not None else new
    from datasets import SIGNAL_HELP, YNU
    spec = {
        "id": "review_" + "".join(ch if ch.isalnum() else "_" for ch in args.name.lower()),
        "title": args.name,
        "description": args.description or f"Check the LLM's {', '.join(args.signal)} label on these threads. "
                                           "The model's evidence is shown, so this is a check of its flags, not a blind label.",
        "sheet": "review", "key": ["th"],
        "make": f'python data_engineering/hubspot/labeler/labeler.py make-threads --name "{args.name}" '
                f'{" ".join("--signal " + s for s in args.signal)} --threads <more ids>',
        "thread_col": "th",
        "show": [{"kind": "meta", "cols": [["client", "Client"], ["th", "Thread"], ["batch", "Batch"],
                                           ["model_signals", "LLM signals"]]},
                 {"kind": "text", "col": "model_evidence", "label": "LLM evidence", "muted": True},
                 {"kind": "text", "col": "model_summary", "label": "LLM summary", "muted": True},
                 {"kind": "thread", "col": "thread"}],
        "fields": [{"type": "choice", "col": c, "required": True, "options": YNU,
                    "label": f"Does the thread really show {s}?", "help": SIGNAL_HELP.get(s, "")}
                   for s, c in zip(args.signal, sig_cols)] + [{"type": "text", "col": "note", "label": "Note (optional)"}],
    }
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        sheet.to_excel(xw, sheet_name="review", index=False)
        ws = xw.sheets["review"]
        for col, width in zip("ABCDEFGHIJK", [10, 8, 24, 30, 50, 50, 90, 16, 16, 16, 40]):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "B2"
        pd.DataFrame({"spec": [json.dumps(spec, ensure_ascii=False)]}).to_excel(
            xw, sheet_name=SPEC_SHEET, index=False, header=False)
        xw.book[SPEC_SHEET].sheet_state = "hidden"
    print(f"{out.name}: {len(new)} threads added, {len(sheet)} in all. It shows up in the labeller "
          f"(refresh the home page if it's open).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    m = sub.add_parser("make-threads", help="a review workbook for a list of full-run threads")
    m.add_argument("--name", required=True, help='e.g. "Competitor flags"; the file is "Thread review - <name>.xlsx"')
    m.add_argument("--signal", action="append", required=True, help="the LLM signal to check (repeatable)")
    m.add_argument("--threads", nargs="*", default=[], help="thread ids (th)")
    m.add_argument("--from-csv", type=Path, help="a CSV with a th column")
    m.add_argument("--description")
    args = ap.parse_args()
    {"status": status, "make-threads": make_threads}.get(args.cmd, serve)(args)


if __name__ == "__main__":
    main()
