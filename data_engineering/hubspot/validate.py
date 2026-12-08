"""Human validation of the thread labels: a blind workbook to fill in, then a score.

    python validate.py sample --run <full_run> [--n 120] [--out <xlsx>]
    python validate.py score  --xlsx <filled xlsx>

sample: picks labelled threads (labels.parquet from `thread_sample.py merge`), oversampling the rare signals
so each gets enough cases, and writes a workbook with the REAL thread text (unscrubbed digest; the file
stays on OneDrive) and empty dropdown columns. The model's labels are in a hidden sheet, so the reviewer is
blind to them. score: reads the filled workbook back and reports agreement per field and, per signal,
the model's precision and recall against the human.

Default output: OneDrive `Hubspot email analysis/Thread labels - validation sample.xlsx`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "explorer"))
from clients import GAPS_XLSX  # noqa: E402
from thread_sample import OUTCOMES, REDUCE_REASONS, SENTIMENT, TOPICS, churn_risk  # noqa: E402

OUT = GAPS_XLSX.parent / "Thread labels - validation sample.xlsx"
CHECK_SIGNALS = ["complaint", "add_staff", "replacement_staff", "reduce_staff", "competitor_or_insourcing",
                 "payment_problem", "price_or_cost_pushback", "staff_performance_issue", "staff_concern"]
YN = ["Y", "N"]
OUTCOME_MEANING = {"resolved": "request answered / issue fixed, nothing left to do",
                   "moved_to_call_or_meeting": "thread ends by setting up or pointing to a call or meeting",
                   "awaiting_cloudstaff": "client asked for something, no Cloudstaff answer follows",
                   "awaiting_client": "Cloudstaff asked the client for something, no client answer follows",
                   "in_progress": "next steps agreed and under way, nobody waiting on a specific reply",
                   "unclear": "cannot tell"}


def thread_text(run: Path, ids: set) -> dict:
    txt = {}
    for p in sorted((run / "batches").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            if d["th"] in ids:
                head = f"SUBJECT: {d['subjects']}\n" + (f"NOTE: {d['note']}\n" if d.get("note") else "")
                body = "\n\n".join(f"[{m['when']}] {m['from']}\n{m['text']}" if m["when"] else m["text"] for m in d["messages"])
                txt[d["th"]] = (head + "\n" + body)[:32000]
    return txt


def sample(args) -> None:
    lab = pd.read_parquet(args.run / "labels.parquet")
    lab = lab.rename(columns={"thread_id": "th"}) if "th" not in lab else lab
    rng = np.random.default_rng(3)
    picked: list = []
    per = max(6, args.n // 15)
    for sg in CHECK_SIGNALS:            # a floor of cases per signal, so recall/precision can be estimated
        pool = lab[lab.signals.map(lambda x: sg in list(x)) & ~lab.th.isin(picked)]
        picked += list(pool.th.sample(min(per, len(pool)), random_state=int(rng.integers(1e6))))
    rest = lab[~lab.th.isin(picked)]
    picked += list(rest.th.sample(max(0, min(args.n - len(picked), len(rest))), random_state=5))
    s = lab.set_index("th").loc[picked].sample(frac=1, random_state=7)
    txt = thread_text(args.run, set(picked))
    s["thread"] = s.index.map(txt)
    s["client_name"] = s.get("client")

    sheet = pd.DataFrame({"th": s.index, "client": s.client_name.values, "thread": s.thread.values,
                          "topic": "", "outcome": "", "client_sentiment": "",
                          **{sg: "" for sg in CHECK_SIGNALS}, "reduce_reason": "", "notes": ""})
    model = s[["llm_topic", "outcome", "client_sentiment", "signals", "reduce_reason"]].copy() \
        if "reduce_reason" in s else s[["llm_topic", "outcome", "client_sentiment", "signals"]].copy()
    model["signals"] = model.signals.map(lambda x: ";".join(x))
    model = model.reset_index()
    with pd.ExcelWriter(args.out, engine="xlsxwriter") as xw:
        pd.DataFrame({"how": [
            "Read each thread in column C and fill the yellow columns. One row per thread.",
            "topic / outcome / client_sentiment: pick from the dropdown (definitions on the 'definitions' sheet).",
            "Signal columns: Y if the thread shows it, N if not. Leave blank only if you skipped the row.",
            "reduce_reason: only when reduce_staff is Y.",
            "The model's answers are hidden; scoring: python validate.py score --xlsx <this file>.",
        ]}).to_excel(xw, sheet_name="readme", index=False)
        sheet.to_excel(xw, sheet_name="validate", index=False)
        defs = pd.DataFrame({"label": list(TOPICS) + OUTCOMES,
                             "meaning": list(TOPICS.values()) + [OUTCOME_MEANING.get(o, "") for o in OUTCOMES]})
        defs.to_excel(xw, sheet_name="definitions", index=False)
        model.to_excel(xw, sheet_name="model", index=False)
        lists = {"topic": list(TOPICS), "outcome": OUTCOMES, "client_sentiment": SENTIMENT, "yn": YN,
                 "reduce_reason": REDUCE_REASONS}
        pd.DataFrame({k: pd.Series(v) for k, v in lists.items()}).to_excel(xw, sheet_name="lists", index=False)
        wb, ws = xw.book, xw.sheets["validate"]
        xw.sheets["model"].hide()
        xw.sheets["lists"].hide()
        wrap = wb.add_format({"text_wrap": True, "valign": "top", "font_size": 9})
        fill = wb.add_format({"bg_color": "#FFF2CC", "valign": "top"})
        ws.set_column("A:B", 14)
        ws.set_column("C:C", 90, wrap)
        n = len(sheet)
        cols = list(sheet.columns)
        letters = {c: i for i, c in enumerate(cols)}
        for c in cols[3:]:
            ws.set_column(letters[c], letters[c], 14 if c != "notes" else 40, fill)
        ref = {"topic": "A", "outcome": "B", "client_sentiment": "C", "yn": "D", "reduce_reason": "E"}
        lens = {k: len(v) for k, v in lists.items()}
        for c in cols[3:-1]:
            key = c if c in ref else "yn"
            ws.data_validation(1, letters[c], n, letters[c],
                               {"validate": "list", "source": f"=lists!${ref[key]}$2:${ref[key]}${lens[key] + 1}"})
        ws.set_default_row(150)
        ws.set_row(0, 20)
        ws.freeze_panes(1, 3)
    print(f"wrote {args.out}: {n} threads ({per} floor per signal for {len(CHECK_SIGNALS)} signals)")


def score(args) -> None:
    h = pd.read_excel(args.xlsx, sheet_name="validate", dtype=str).set_index("th")
    m = pd.read_excel(args.xlsx, sheet_name="model", dtype=str).set_index("th")
    h.index, m.index = h.index.astype(int), m.index.astype(int)
    done = h[h.topic.notna()]
    print(f"rows filled: {len(done)} of {len(h)}")
    if done.empty:
        return
    m = m.loc[done.index]
    for col, mc in (("topic", "llm_topic"), ("outcome", "outcome"), ("client_sentiment", "client_sentiment")):
        ok = done[col].str.strip() == m[mc]
        print(f"{col:18} agreement {ok.mean():.0%}  (n={ok.size})")
    msig = m.signals.fillna("").str.split(";")
    rows = []
    for sg in CHECK_SIGNALS:
        hy = done[sg].str.upper().str.strip().eq("Y")
        my = msig.map(lambda x: sg in x)
        tp = int((hy & my).sum())
        rows.append({"signal": sg, "human_Y": int(hy.sum()), "model_Y": int(my.sum()), "both": tp,
                     "recall": tp / hy.sum() if hy.sum() else None, "precision": tp / my.sum() if my.sum() else None})
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    hsig = done[CHECK_SIGNALS].apply(lambda r: [s for s in CHECK_SIGNALS if str(r[s]).upper().strip() == "Y"], axis=1)
    hr = [churn_risk(a, b) for a, b in zip(hsig, done.client_sentiment)]
    mr = [churn_risk(a, b) for a, b in zip(msig, m.client_sentiment)]
    print(f"churn risk (rule on human vs model labels) agreement: {np.mean(np.array(hr) == np.array(mr)):.0%}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sample")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--n", type=int, default=120)
    p.add_argument("--out", type=Path, default=OUT)
    p = sub.add_parser("score")
    p.add_argument("--xlsx", type=Path, default=OUT)
    args = ap.parse_args()
    {"sample": sample, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
