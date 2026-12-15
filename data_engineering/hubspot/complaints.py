"""LLM classification of client complaint candidates, run by in-session Claude agents (no API key).

    python complaints.py prep   --signals <dir> --work <dir> [--batches 20]
        writes <work>/brief.md and <work>/batches/bNN.jsonl (one candidate per line)
    (agents read brief.md + one batch, write <work>/out/bNN.jsonl)
    python complaints.py merge  --signals <dir> --work <dir>
        validates every output line (schema, evidence is a quote from the message) and writes
        <work>/complaints.parquet; lists missing/invalid ids so those batches can be re-run
    python complaints.py sample --work <dir> --n 200 --out <xlsx>
        stratified validation sample for hand-labelling (+ blind judge input <work>/judge/sample.jsonl)
    python complaints.py score  --work <dir> --judge <jsonl> [--human <xlsx>] [--run <full_run>] [--write <parquet>]
        agreement of the classifier with the blind judge and/or the human labels: precision / recall weighted
        to the complaint net, by stratum and writer, target / severity / churn_threat; with --run, the full
        run's thread labels (signal_messages.parquet) for the same messages
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import load_clients  # noqa: E402

TARGETS = [
    "staff_performance",        # quality of work, mistakes, productivity, skills of the Cloudstaff staff member
    "staff_attendance",         # absences, lateness, availability, unplanned leave, internet/power outages at home
    "staff_conduct",            # behaviour, honesty, policy breach, communication manner of the staff member
    "recruitment",              # slow or poor candidates, interview process, replacement delays
    "responsiveness",           # Cloudstaff slow to reply, no follow-up, chasing for answers
    "account_management",       # communication, handling of an issue, broken promises, lack of support
    "billing",                  # invoices, overcharging, price/rate increases, credits, payment disputes
    "it_systems",               # equipment, IT setup, access, security tools, connectivity provided by Cloudstaff
    "onboarding_offboarding",   # start dates, setup delays, handover, offboarding process
    "contract",                 # terms, notice period, SOW, buy-out
    "other",
]
NOT_REASONS = [
    "neutral_disengagement",    # client ends/reduces staff or contract but expresses no dissatisfaction
    "routine_request",          # normal request, question, scheduling, admin
    "recruitment_neutral",      # candidate feedback/selection without dissatisfaction with Cloudstaff
    "positive",                 # praise, thanks
    "complaint_about_third_party",  # unhappy with someone other than Cloudstaff/its staff (their own customer, vendor)
    "cloudstaff_voice",         # text is actually written by Cloudstaff (misattributed sender) or quoted
    "other",
]

BRIEF = f"""# Brief: client complaint classification (Cloudstaff email)

Cloudstaff provides offshore staff (mostly in the Philippines) to client businesses. Each item is ONE
email message written by someone at a CLIENT company to Cloudstaff (account managers, recruiters, billing).
You decide whether that message is a complaint by the client about Cloudstaff or the staff Cloudstaff
provides, and if so what it is about.

Each input line is JSON with: id, client (client company name), writer ("client", or "Cloudstaff staff" =
an offshore staff member writing from the address the client gave them), date, subject, prev_message (the message
this one most likely answers, may be empty, for context only), message (the client's own words; quoted
history and signatures were removed, but some may remain).

## Rules
1. Judge ONLY `message`. `prev_message` is context. Quoted older text inside `message` that is clearly
   not the client's new words does not count.
2. A complaint = the client expresses dissatisfaction, frustration, disappointment or concern about
   Cloudstaff or its staff, OR reports a problem caused by them and asks for it to be fixed, OR chases
   something overdue with impatience ("still waiting", "third time asking").
3. Ending or reducing staff is NOT by itself a complaint. If the client gives a dissatisfaction reason
   (performance, attendance, cost/value, service), it IS a complaint (and churn_threat = true).
4. A neutral question about an invoice is not a complaint; disputing a charge or objecting to a price is.
5. Unhappiness with the client's own customers, vendors or a candidate's interview performance (where
   Cloudstaff did nothing wrong) is NOT a complaint (not_reason = complaint_about_third_party or
   recruitment_neutral). Complaining that candidates presented are poor or slow IS a complaint (recruitment).
6. If writer is "client" but the text reads as written by Cloudstaff (e.g. signed by a Cloudstaff person,
   "our team will ..." from Cloudstaff's side), set is_complaint=false, not_reason=cloudstaff_voice.
   If writer is "Cloudstaff staff", judge it like a client message: a concern the staff member raises
   (about their own equipment, pay, treatment, or on the client's behalf about another staff member or
   Cloudstaff's service) counts as a complaint; it is reported separately as raised by staff.
7. evidence: copy the most telling sentence EXACTLY as it appears in `message` (max 200 characters,
   a contiguous substring, no edits). Required when is_complaint is true; otherwise may be "".

## Output: one JSON object per input line, same order, written as JSONL, with exactly these keys
- "id": same as input
- "is_complaint": true/false
- "target": one of {TARGETS} (null when not a complaint). Pick the main one.
- "target_2": a second target or null
- "severity": "low" (mild irritation, polite concern) | "medium" (clear dissatisfaction, asks for a fix)
  | "high" (escalation to management, strong language, demands refund/credit, threat to leave) ; null when not a complaint
- "churn_threat": true if the client threatens or announces ending/reducing staff or the contract
  because of a problem (also when is_complaint is false for neutral disengagement? NO: then false)
- "disengagement_notice": true if the client announces ending or reducing any staff or the contract,
  for any reason (complaint or not)
- "not_reason": one of {NOT_REASONS} when is_complaint is false, else null
- "evidence": exact substring of message (see rule 7)
- "confidence": number 0-1
"""

KEYS = ["id", "is_complaint", "target", "target_2", "severity", "churn_threat", "disengagement_notice",
        "not_reason", "evidence", "confidence"]


def candidates(signals: Path) -> pd.DataFrame:
    ms = pd.read_parquet(signals / "message_signals.parquet")
    names = load_clients().drop_duplicates("shortcode").set_index("shortcode").client_name
    ms = ms.sort_values(["thread_id", "sent", "pos"], ascending=[True, True, False])
    ms["prev_own"] = ms.groupby("thread_id").own.shift(1)
    c = ms[ms.complaint_kw].copy()
    c = c.reset_index(drop=True)
    c["raised_by"] = np.where(c.party.eq("cs_staff"), "staff", "client")
    c["id"] = [f"C{i:05d}" for i in range(len(c))]
    c["client"] = c.thread_client.map(names).fillna(c.thread_client).fillna("")
    for col in ("own", "prev_own", "subject"):
        c[col] = c[col].fillna("").astype(str)
    return c


def prep(args) -> None:
    c = candidates(args.signals)
    w = args.work
    (w / "batches").mkdir(parents=True, exist_ok=True)
    (w / "out").mkdir(exist_ok=True)
    (w / "brief.md").write_text(BRIEF, encoding="utf-8")
    c[["id", "mkey", "thread_id", "row", "thread_client", "client", "sent", "subject", "from_email", "own",
       "prev_own", "complaint_hit", "raised_by"]].to_parquet(w / "candidates.parquet")
    n = args.batches
    for b in range(n):
        part = c.iloc[b::n]
        with open(w / "batches" / f"b{b:02d}.jsonl", "w", encoding="utf-8") as f:
            for r in part.itertuples():
                f.write(json.dumps({
                    "id": r.id, "client": r.client, "writer": "Cloudstaff staff" if r.raised_by == "staff" else "client",
                    "date": str(r.sent)[:10], "subject": (r.subject or "")[:200],
                    "prev_message": (r.prev_own or "")[:600], "message": (r.own or "")[:2500],
                }, ensure_ascii=False) + "\n")
    print(f"{len(c):,} candidates in {n} batches -> {w}")


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def validate(rec: dict, message: str) -> list[str]:
    errs = []
    if set(rec) != set(KEYS):
        errs.append(f"keys {sorted(set(rec) ^ set(KEYS))}")
    if not isinstance(rec.get("is_complaint"), bool):
        errs.append("is_complaint")
    if rec.get("is_complaint"):
        if rec.get("target") not in TARGETS:
            errs.append("target")
        if rec.get("target_2") not in TARGETS + [None]:
            errs.append("target_2")
        if rec.get("severity") not in ("low", "medium", "high"):
            errs.append("severity")
        ev = norm_ws(rec.get("evidence"))
        if not ev or ev[:150] not in norm_ws(message):
            errs.append("evidence not in message")
    elif rec.get("not_reason") not in NOT_REASONS:
        errs.append("not_reason")
    for k in ("churn_threat", "disengagement_notice"):
        if not isinstance(rec.get(k), bool):
            errs.append(k)
    return errs


def merge(args) -> None:
    w = args.work
    cand = pd.read_parquet(w / "candidates.parquet").set_index("id")
    msg = {}
    for p in sorted((w / "batches").glob("b*.jsonl")):
        for line in open(p, encoding="utf-8"):
            d = json.loads(line)
            msg[d["id"]] = (p.stem, d["message"])
    got, bad = {}, []
    for p in sorted((w / "out").glob("b*.jsonl")):
        for i, line in enumerate(open(p, encoding="utf-8")):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                bad.append((p.stem, f"line {i + 1}", "not json"))
                continue
            rid = rec.get("id")
            if rid not in msg:
                bad.append((p.stem, rid, "unknown id"))
                continue
            errs = validate(rec, msg[rid][1])
            if errs:
                bad.append((p.stem, rid, ";".join(errs)))
            else:
                got[rid] = rec
    missing = sorted(set(msg) - set(got))
    print(f"valid {len(got):,} / {len(msg):,}; invalid {len(bad)}; missing {len(missing)}")
    by_batch = pd.Series([msg[m][0] for m in missing]).value_counts()
    if len(by_batch):
        print("missing by batch:", by_batch.to_dict())
    for b in bad[:15]:
        print("  ", b)
    (w / "missing_ids.json").write_text(json.dumps({"missing": missing, "invalid": bad}, indent=1), encoding="utf-8")
    res = pd.DataFrame(got.values()).set_index("id")
    out = cand.join(res, how="left")
    if args.signals:   # (re)attach who wrote each message from the current signals (older runs lack it)
        party = pd.read_parquet(args.signals / "message_signals.parquet", columns=["mkey", "party"]) \
            .drop_duplicates("mkey").set_index("mkey").party
        out["raised_by"] = np.where(out.mkey.map(party).eq("cs_staff"), "staff", "client")
    if "raised_by" in out:
        print("confirmed complaints by writer:",
              out[out.is_complaint == True].raised_by.value_counts().to_dict())  # noqa: E712
    out.reset_index().to_parquet(w / "complaints.parquet")
    r = out[out.is_complaint.notna()]
    print(f"complaints: {int(r.is_complaint.sum()):,} of {len(r):,} candidates "
          f"({r.is_complaint.mean():.0%}); churn_threat {int(r.churn_threat.sum()):,}; "
          f"disengagement_notice {int(r.disengagement_notice.sum()):,}")
    print(r[r.is_complaint == True].target.value_counts().to_dict())  # noqa: E712


def sample(args) -> None:
    w = args.work
    c = pd.read_parquet(w / "complaints.parquet")
    c = c[c.is_complaint.notna()].copy()
    # strata: complaint by target (with a floor), plus non-complaints by not_reason, oversampling high severity
    c["stratum"] = c.apply(lambda r: f"Y:{r.target}" if r.is_complaint else f"N:{r.not_reason}", axis=1)
    n = args.n
    sizes = c.stratum.value_counts()
    alloc = (sizes / sizes.sum() * n).round().clip(lower=6).astype(int)
    alloc = alloc.clip(upper=sizes)
    s = pd.concat([c[c.stratum == k].sample(v, random_state=7) for k, v in alloc.items()])
    s["weight"] = s.stratum.map(sizes / alloc)
    s = s.sample(frac=1, random_state=3).reset_index(drop=True)
    s["sample_id"] = [f"S{i:03d}" for i in range(1, len(s) + 1)]
    (w / "judge").mkdir(exist_ok=True)
    with open(w / "judge" / "sample.jsonl", "w", encoding="utf-8") as f:
        for r in s.itertuples():
            f.write(json.dumps({"id": r.id, "client": r.client, "date": str(r.sent)[:10],
                                "subject": (r.subject or "")[:200], "prev_message": (r.prev_own or "")[:600],
                                "message": (r.own or "")[:2500]}, ensure_ascii=False) + "\n")
    s.to_parquet(w / "sample.parquet")
    sheet = pd.DataFrame({
        "sample_id": s.sample_id, "id": s.id, "client": s.client, "date": s.sent.astype(str).str[:10],
        "subject": s.subject, "message": s.own.str[:3000], "context (previous message)": s.prev_own.str[:800],
        "human_is_complaint (Y/N)": "", "human_target": "", "human_severity": "", "human_churn_threat (Y/N)": "",
        "reviewer_comment": "",
        "model_is_complaint": s.is_complaint.map({True: "Y", False: "N"}), "model_target": s.target,
        "model_severity": s.severity, "model_churn_threat": s.churn_threat.map({True: "Y", False: "N"}),
        "model_evidence": s.evidence, "stratum": s.stratum, "weight": s.weight.round(2),
    })
    with pd.ExcelWriter(args.out, engine="xlsxwriter") as xw:
        sheet.to_excel(xw, sheet_name="sample", index=False)
        pd.DataFrame({"target": TARGETS}).to_excel(xw, sheet_name="targets", index=False)
        ws = xw.sheets["sample"]
        wb = xw.book
        wrap = wb.add_format({"text_wrap": True, "valign": "top"})
        hum = wb.add_format({"bg_color": "#FFF2CC", "valign": "top"})
        ws.set_column("A:D", 12, wrap)
        ws.set_column("E:E", 30, wrap)
        ws.set_column("F:F", 70, wrap)
        ws.set_column("G:G", 40, wrap)
        ws.set_column("H:L", 16, hum)
        ws.set_column("M:Q", 16, wrap)
        ws.set_column("R:S", 12)
        last = len(sheet) + 1
        ws.data_validation(f"H2:H{last}", {"validate": "list", "source": ["Y", "N"]})
        ws.data_validation(f"K2:K{last}", {"validate": "list", "source": ["Y", "N"]})
        ws.data_validation(f"I2:I{last}", {"validate": "list", "source": f"=targets!$A$2:$A${len(TARGETS) + 1}"})
        ws.data_validation(f"J2:J{last}", {"validate": "list", "source": ["low", "medium", "high"]})
        ws.freeze_panes(1, 1)
        ws.autofilter(0, 0, last - 1, len(sheet.columns) - 1)
        # model columns hidden so the review is blind; unhide to compare afterwards
        ws.set_column("M:Q", 16, wrap, {"hidden": True})
    print(f"sample {len(s)} rows -> {args.out}")


def agreement(a: pd.Series, b: pd.Series) -> str:
    ok = a.notna() & b.notna()
    return f"{(a[ok] == b[ok]).mean():.1%} (n={ok.sum()})"


def score(args) -> None:
    w = args.work
    s = pd.read_parquet(w / "sample.parquet").set_index("id")
    if args.judge:
        j = pd.read_json(args.judge, lines=True).set_index("id")
        s = s.join(j[["is_complaint", "target", "severity", "churn_threat"]].add_prefix("judge_"))
        print("classifier vs blind judge:")
        print("  is_complaint", agreement(s.is_complaint, s.judge_is_complaint))
        both = s.is_complaint.eq(True) & s.judge_is_complaint.eq(True)
        print("  target (both complaint)", agreement(s.target[both], s.judge_target[both]))
        print("  churn_threat", agreement(s.churn_threat, s.judge_churn_threat))
        wt = s.weight
        agree = (s.is_complaint == s.judge_is_complaint)
        print(f"  is_complaint weighted to population: {(agree * wt).sum() / wt.sum():.1%}")
        s.reset_index().to_parquet(w / "sample_judged.parquet")
    if args.human:
        score_human(s, args)


def prf(model: pd.Series, human: pd.Series, wt: pd.Series | None = None) -> str:
    """Precision / recall / accuracy of a yes/no model column against the human one (weighted if wt given)."""
    wt = pd.Series(1.0, index=model.index) if wt is None else wt
    m, h = model.astype(bool), human.astype(bool)
    tp, fp, fn = (wt * (m & h)).sum(), (wt * (m & ~h)).sum(), (wt * (~m & h)).sum()
    p = tp / (tp + fp) if tp + fp else float("nan")
    r = tp / (tp + fn) if tp + fn else float("nan")
    acc = (wt * (m == h)).sum() / wt.sum()
    return f"precision {p:.1%}  recall {r:.1%}  accuracy {acc:.1%}  (tp {int((m & h).sum())}, fp {int((m & ~h).sum())}, fn {int((~m & h).sum())}, n {len(m)})"


def score_human(s: pd.DataFrame, args) -> None:
    """The classifier (and the blind judge, and the full run's thread labels if --run) against the hand labels.
    The sample is stratified on the classifier's own answer, so `weight` (stratum size / sampled) gives figures
    for all complaint-net candidates. Recall is only within the keyword net: complaints it missed are not here."""
    h = pd.read_excel(args.human).set_index("id")
    h = h[h["human_is_complaint (Y/N)"].isin(["Y", "N"])]
    cols = ["human_is_complaint (Y/N)", "human_target", "human_severity", "human_churn_threat (Y/N)", "reviewer_comment"]
    s2 = s.join(h[cols], how="inner")
    c = pd.read_parquet(args.work / "complaints.parquet", columns=["id", "raised_by"]).set_index("id")
    s2 = s2.join(c)
    hy = s2["human_is_complaint (Y/N)"].eq("Y")
    my = s2.is_complaint.eq(True)
    pd.set_option("display.width", 200)
    print(f"\nclassifier vs human ({len(s2)} hand-labelled messages; {hy.sum()} complaints by hand)")
    print("  is_complaint, as sampled:       ", prf(my, hy))
    print("  is_complaint, weighted to net:  ", prf(my, hy, s2.weight))
    if "judge_is_complaint" in s2:
        print("  blind judge vs human, weighted: ", prf(s2.judge_is_complaint.eq(True), hy, s2.weight))
    print("  by who wrote it (raised_by):")
    for rb, g in s2.groupby("raised_by"):
        print(f"    {rb:7s}", prf(g.is_complaint.eq(True), g["human_is_complaint (Y/N)"].eq("Y"), g.weight))
    st = s2.assign(hy=hy).groupby("stratum").agg(n=("hy", "size"), human_yes=("hy", "mean"), weight=("weight", "first"))
    print("\n  per stratum (the classifier's answer): share the human called a complaint")
    print(st.sort_values("n", ascending=False).round(2).to_string().replace("\n", "\n    "))
    both = my & hy
    print(f"\n  where both say complaint (n={both.sum()}):")
    print("    target  ", agreement(s2.target[both], s2.human_target[both]))
    if "target_2" in s2:
        t2 = (s2.target == s2.human_target) | (s2.target_2 == s2.human_target)
        print(f"    target or target_2 = human target: {t2[both].mean():.1%}")
    print("    severity", agreement(s2.severity[both], s2.human_severity[both]))
    order = {"low": 0, "medium": 1, "high": 2}
    d = (s2.severity.map(order) - s2.human_severity.map(order))[both].dropna()
    print(f"    severity: model higher {(d > 0).mean():.0%}, lower {(d < 0).mean():.0%}")
    print(pd.crosstab(s2.severity[both], s2.human_severity[both]).to_string().replace("\n", "\n      ").join(["      ", ""]))
    print("    target confusion (model rows, human columns), mismatches only:")
    mm = s2[both & (s2.target != s2.human_target)]
    print(mm.groupby(["target", "human_target"]).size().sort_values(ascending=False).to_string().replace("\n", "\n      ").join(["      ", ""]))
    ct = s2.churn_threat.eq(True)
    print("\n  churn_threat, all messages:      ", prf(ct, s2["human_churn_threat (Y/N)"].eq("Y")))
    print("  churn_threat, weighted:          ", prf(ct, s2["human_churn_threat (Y/N)"].eq("Y"), s2.weight))
    if args.run:
        score_against_run(s2, hy, args.run)
    if args.write:
        out = s2.assign(human_complaint=hy).reset_index()
        out.to_parquet(args.write)
        print(f"\nwrote {args.write}")


def score_against_run(s2: pd.DataFrame, hy: pd.Series, run: Path) -> None:
    """The full run's thread labels for the same messages. Message level: is the email one of the thread's
    complaint emails in signal_messages.parquet (best source per thread: group1 > cp > main run > single email).
    Thread level: does the thread carry `complaint` at all. Human N with a complaint thread is not a false
    positive at thread level (another email may complain), so only the message level gets a precision."""
    import fulltext
    sm = pd.read_parquet(run / "signal_messages.parquet")
    cm = sm[sm.signal == "complaint"]
    lab = pd.read_parquet(run / "labels.parquet", columns=["thread_id", "signals", "label_source"]).set_index("thread_id")
    # cp verdicts (complaint true/false on full text) are not in labels.parquet: apply them here
    cp = {}
    for name in (n for n in fulltext.manifest() if n.startswith("c")):
        if fulltext.check_batch(name)[0] == "done":
            cp.update({r["th"]: bool(r.get("complaint")) for r in fulltext.read_out(name)})
    inrun = s2.thread_id.isin(lab.index)
    g, h = s2[inrun], hy[inrun]
    lab_c = g.thread_id.map(lambda t: "complaint" in list(lab.signals[t] if lab.signals[t] is not None else []))
    thr = pd.Series([cp.get(t, l) for t, l in zip(g.thread_id, lab_c)], index=g.index)
    # per-email rows exist where a source listed the emails: b369+, cp, group1 relabels, single client email
    covered = g.thread_id.isin(cm.th) | (~thr)
    msg = g.mkey.isin(cm.mkey)
    print(f"\nfull run (thread labels) vs human: {inrun.sum()} of {len(s2)} messages are in run threads")
    print(f"  thread has complaint (labels.parquet + cp verdicts), recall of human complaints: {thr[h].mean():.1%} "
          f"(n={h.sum()}); without cp: {lab_c[h].mean():.1%}")
    print(f"  human 'not a complaint' messages in a complaint thread: {thr[~h].mean():.1%} (n={(~h).sum()}; "
          "not an error at thread level)")
    print(f"  message level, threads with per-email rows ({covered.sum()} messages; group1 threads not yet relabelled have none):")
    print("    message is a complaint email:          ", prf(msg[covered], h[covered]))
    print("    message is a complaint email, weighted:", prf(msg[covered], h[covered], g.weight[covered]))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep")
    p.add_argument("--signals", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--batches", type=int, default=20)
    p = sub.add_parser("merge")
    p.add_argument("--signals", type=Path)
    p.add_argument("--work", type=Path, required=True)
    p = sub.add_parser("sample")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("score")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--judge", type=Path)
    p.add_argument("--human", type=Path)
    p.add_argument("--run", type=Path, help="full_run folder: also score its thread labels against the human ones")
    p.add_argument("--write", type=Path, help="write the joined human + model table here (parquet)")
    args = ap.parse_args()
    {"prep": prep, "merge": merge, "sample": sample, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
