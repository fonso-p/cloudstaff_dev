"""Human validation of the thread labels (schema v3): a blind workbook to fill in, then a score.

    python validate.py sample [--table <train_v1.parquet>] [--out <xlsx>] [--rare 28] [--common 10]
                              [--hard 60] [--random 60] [--splits cal,test] [--force]
    python validate.py score  [--xlsx <filled xlsx>] [--split all|test|cal] [--preds <parquet|jsonl>]

sample: built from scratch on work/datasets/train_v1.parquet (build_training_table.py), so the reviewer reads
the same full text the models see (CRM header + every message, reply-ordered). Only clients in the cal / test
splits are drawn, so the workbook stays a held-out benchmark for Tier 1 and Tier 2. Threads whose signals are
masked (digest hid messages, not yet relabelled) are never drawn. Pools, in order (a thread counts once, in
the first pool that picks it):
  rare:<signal>     --rare positives each of competitor_or_insourcing, escalation_to_management,
                    notice_period_dispute (b339+ labels only), reduce_staff, staff_concern
  exit_proxy        --rare threads with v2 churn_risk "medium" (complaint or pushback with negative tone or
                    escalation, payment trouble, competitor): candidate positives for the new churn_threat
  common:<signal>   --common positives each of the other v2 signals
  hard:<kind>       --hard hard negatives, in three kinds: complaint keywords / apologies with no friction
                    signal; negative or mixed client tone with no friction signal; exit words (reduce,
                    terminate, cancel, notice ...) with no reduce_staff
  random            --random threads drawn uniformly from what is left
Each row carries its pool, the pool's eligible size and a weight (eligible / drawn), so `score` can report
prevalence-weighted precision and recall as well as the raw counts.

The model's labels (v2 mapped to v3 with schema_v3.from_v2) are in a hidden sheet, so the reviewer is blind.
Human columns follow schema v3: topic, subtopic, topic_2, nature, client_sentiment, all 15 signals Y/N,
complaint_target + complaint_severity (when complaint), praise_target (when praise), reduce_reason (when
reduce_staff). Fill in the labeller app (labeler/) or directly in Excel.

Default output: OneDrive `Hubspot email analysis/Thread labels - validation sample.xlsx` (client data: never
commit it).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from full_run import RUN  # noqa: E402
from schema_v3 import (COMPLAINT_SEVERITY, COMPLAINT_TARGETS, FRICTION_SIGNALS, NATURE, PRAISE_TARGETS,  # noqa: E402
                       REDUCE_REASONS, SENTIMENT, SIGNALS, SUBTOPICS, TOPICS, any_client_friction)

OUT = RUN.parent.parent / "Thread labels - validation sample.xlsx"
TABLE = RUN.parent / "datasets" / "train_v1.parquet"
RARE = ["competitor_or_insourcing", "escalation_to_management", "notice_period_dispute", "reduce_staff", "staff_concern"]
COMMON = [s for s in SIGNALS if s not in RARE and s != "churn_threat"]
CHECK_SIGNALS = list(SIGNALS)              # every v3 signal is a Y/N column
DETAIL = {"complaint_target": "complaint", "complaint_severity": "complaint", "praise_target": "praise",
          "reduce_reason": "reduce_staff"}
EXIT_WORDS = re.compile(r"\b(?:reduc\w*|terminat\w*|cancel\w*|let\s+(?:\w+\s+)?go|end\w*\s+(?:the|our|this)\s+"
                        r"(?:contract|agreement|engagement|arrangement)|notice\s+period|offboard\w*|wind\s+down)\b", re.I)
TEXT_MAX = 32000                           # Excel cell limit is 32,767
YN = ["Y", "N"]
SUBTOPIC_LIST = sorted({s for subs in SUBTOPICS.values() for s in subs} | {"other"})
FIELDS = ["topic", "subtopic", "topic_2", "nature", "client_sentiment", *CHECK_SIGNALS, *DETAIL]


def has(sig: str):
    return lambda x: sig in list(x)


def draw(t: pd.DataFrame, args) -> pd.DataFrame:
    """The sample: th, pool, eligible, drawn (one row per thread)."""
    rng = np.random.default_rng(args.seed)
    taken: set = set()
    rows = []

    def take(pool: str, mask: pd.Series, n: int) -> None:
        cand = t[mask & ~t.thread_id.isin(taken)]
        k = min(n, len(cand))
        if not k:
            print(f"  {pool}: no candidates")
            return
        pick = cand.thread_id.to_numpy()[rng.choice(len(cand), k, replace=False)]
        taken.update(pick)
        rows.extend({"th": int(th), "pool": pool, "eligible": len(cand), "drawn": k} for th in pick)
        print(f"  {pool:44s} {k:3d} of {len(cand):6,}")

    sig = t.y_signals
    friction = sig.map(any_client_friction)
    for s in RARE:
        m = sig.map(has(s))
        if s == "notice_period_dispute":
            m &= ~t.mask_notice_period_dispute
        if s == "competitor_or_insourcing":
            m &= ~t.mask_competitor_or_insourcing
        take(f"rare:{s}", m, args.rare)
    take("exit_proxy", t.y_churn_risk_v2.eq("medium"), args.rare)   # "high" is reduce_staff (own pool)
    for s in COMMON:
        take(f"common:{s}", sig.map(has(s)), args.common)
    h = args.hard // 3
    kw = (t.f_complaint_kw.fillna(0) > 0) | (t.f_apologies.fillna(0) > 0)
    take("hard:keywords_no_friction", kw & ~friction, h)
    take("hard:negative_tone_no_friction", t.y_client_sentiment.isin(["negative", "mixed"]) & ~friction, h)
    take("hard:exit_words_no_reduce", t.text.str.contains(EXIT_WORDS) & ~sig.map(has("reduce_staff")), args.hard - 2 * h)
    take("random", pd.Series(True, index=t.index), args.random)
    s = pd.DataFrame(rows)
    s["weight"] = s.eligible / s.drawn
    return s


def sample(args) -> None:
    if args.out.exists() and not args.force:
        sys.exit(f"{args.out} exists: it may hold filled-in answers (use --force to replace it)")
    t = pd.read_parquet(args.table)
    splits = args.splits.split(",")
    t = t[t.split.isin(splits) & ~t.mask_signals].reset_index(drop=True)
    print(f"eligible threads ({'/'.join(splits)} splits, signals not masked): {len(t):,}")
    s = draw(t, args)
    s = s.sample(frac=1, random_state=args.seed).reset_index(drop=True)
    d_all = t.set_index("thread_id")
    if not args.no_test_first and "test" in splits and len(splits) > 1:
        # Place untainted `test`-split threads first (shuffled within each split) so reviewers finish
        # a strictly held-out gold set before moving on to `cal`-split threads.
        s["_is_test"] = d_all.loc[s.th, "split"].eq("test").values
        s = s.sort_values("_is_test", ascending=False, kind="stable").drop(columns=["_is_test"]).reset_index(drop=True)
    d = d_all.loc[s.th]

    sheet = pd.DataFrame({"th": s.th.values, "client": d.client.values,
                          "thread": d.text.str.slice(0, TEXT_MAX).values, **{f: "" for f in FIELDS}, "notes": ""})
    model = pd.DataFrame({"th": s.th.values, "pool": s.pool.values, "eligible": s.eligible.values,
                          "drawn": s.drawn.values, "weight": s.weight.values,
                          "topic": d.y_topic.values, "subtopic": d.y_subtopic.values, "topic_2": d.y_topic_2.values,
                          "nature": d.y_nature.values, "client_sentiment": d.y_client_sentiment.values,
                          "signals": d.y_signals.map(";".join).values,
                          "praise_target": d.y_praise_target.values, "reduce_reason": d.y_reduce_reason.values,
                          "mask_nature": d.mask_nature.values, "mask_subtopic_new": d.mask_subtopic_new.values,
                          "mask_notice_period_dispute": d.mask_notice_period_dispute.values,
                          "mask_competitor_or_insourcing": d.mask_competitor_or_insourcing.values,
                          "label_source": d.label_source.values, "batch": d.batch.values, "split": d.split.values})
    lists = {"topic": list(TOPICS), "subtopic": SUBTOPIC_LIST, "nature": list(NATURE), "client_sentiment": SENTIMENT,
             "yn": YN, "complaint_target": COMPLAINT_TARGETS, "complaint_severity": list(COMPLAINT_SEVERITY),
             "praise_target": PRAISE_TARGETS, "reduce_reason": list(REDUCE_REASONS)}
    defs = pd.DataFrame(
        [("topic", k, v) for k, v in TOPICS.items()]
        + [("subtopic", f"{tp} / {k}", v) for tp, subs in SUBTOPICS.items() for k, v in subs.items()]
        + [("nature", k, v) for k, v in NATURE.items()]
        + [("signal", k, v) for k, v in SIGNALS.items()]
        + [("complaint_severity", k, v) for k, v in COMPLAINT_SEVERITY.items()]
        + [("reduce_reason", k, v) for k, v in REDUCE_REASONS.items()],
        columns=["field", "label", "meaning"])
    with pd.ExcelWriter(args.out, engine="xlsxwriter") as xw:
        pd.DataFrame({"how": [
            "Read each thread in column C and fill the yellow columns. One row per thread.",
            "The first line of each thread is the client's record at the time (status, seats, tenure): use it.",
            "topic / subtopic / nature / client_sentiment: pick from the dropdown (definitions sheet). topic_2: only "
            "if the thread clearly covers a second, different topic.",
            "Signal columns: Y if the thread shows it, N if not (rules: schema_v3.py brief, or the definitions sheet).",
            "complaint_target / complaint_severity only when complaint is Y; praise_target only when praise is Y; "
            "reduce_reason only when reduce_staff is Y.",
            "churn_threat: the client signals it may END or SHRINK the whole relationship. Not: one staff member "
            "replaced, a fee dispute, frustration with no exit language.",
            "The model's answers are hidden; scoring: python validate.py score --xlsx <this file>.",
        ]}).to_excel(xw, sheet_name="readme", index=False)
        sheet.to_excel(xw, sheet_name="validate", index=False)
        defs.to_excel(xw, sheet_name="definitions", index=False)
        model.to_excel(xw, sheet_name="model", index=False)
        pd.DataFrame({k: pd.Series(v) for k, v in lists.items()}).to_excel(xw, sheet_name="lists", index=False)
        wb, ws = xw.book, xw.sheets["validate"]
        xw.sheets["model"].hide()
        xw.sheets["lists"].hide()
        wrap = wb.add_format({"text_wrap": True, "valign": "top", "font_size": 9})
        fill = wb.add_format({"bg_color": "#FFF2CC", "valign": "top"})
        ws.set_column("A:B", 14)
        ws.set_column("C:C", 90, wrap)
        xw.sheets["definitions"].set_column("A:B", 34)
        xw.sheets["definitions"].set_column("C:C", 110)
        n, cols = len(sheet), list(sheet.columns)
        col_of = {c: i for i, c in enumerate(cols)}
        list_col = {k: chr(ord("A") + i) for i, k in enumerate(lists)}
        for c in FIELDS + ["notes"]:
            ws.set_column(col_of[c], col_of[c], 40 if c == "notes" else 14, fill)
        for c in FIELDS:
            key = "topic" if c == "topic_2" else (c if c in lists else "yn")
            ws.data_validation(1, col_of[c], n, col_of[c], {"validate": "list",
                               "source": f"=lists!${list_col[key]}$2:${list_col[key]}${len(lists[key]) + 1}"})
        ws.set_default_row(150)
        ws.set_row(0, 20)
        ws.freeze_panes(1, 3)
    print(f"wrote {args.out}: {n} threads; pools: " + ", ".join(f"{k} {v}" for k, v in
                                                                 s.pool.str.split(":").str[0].value_counts().items()))


def _yn(x) -> bool:
    return str(x).strip().upper() == "Y"


def _blank(x) -> bool:
    return x is None or (isinstance(x, float) and x != x) or str(x).strip() in ("", "nan", "None")


def _load_preds(path: Path) -> pd.DataFrame:
    """Load external Tier 1 / Tier 2 predictions (parquet or jsonl) indexed by int `th`."""
    if path.suffix.lower() in (".jsonl", ".ndjson"):
        p = pd.read_json(path, lines=True)
    else:
        p = pd.read_parquet(path)
    key = "th" if "th" in p.columns else ("thread_id" if "thread_id" in p.columns else None)
    if key is None:
        raise ValueError(f"{path}: expected `th` or `thread_id` column")
    p = p.copy()
    p[key] = p[key].astype(int)
    return p.drop_duplicates(key, keep="last").set_index(key)


def _pred_signal_series(preds: pd.DataFrame, sg: str, idx: pd.Index) -> pd.Series | None:
    """Extract boolean Series for signal `sg` from external predictions, or None if not predicted."""
    for col in (sg, f"y_{sg}", f"pred_{sg}"):
        if col in preds.columns:
            s = preds[col].reindex(idx)
            if s.isna().all():
                return None
            return s.map(lambda v: v is True or str(v).strip().upper() in ("Y", "TRUE", "1"))
    if "signals" in preds.columns:
        raw = preds["signals"].reindex(idx)
        return raw.map(lambda x: sg in (list(x) if isinstance(x, (list, tuple, np.ndarray))
                                        else str(x or "").split(";")))
    return None


def _competitor_mask_v2(m: pd.DataFrame) -> pd.Series:
    """True for unmasked rows (keep=True) on v2 competitor_or_insourcing (excludes b000-b049 unless fulltext)."""
    if "mask_competitor_or_insourcing" in m.columns:
        return m.mask_competitor_or_insourcing.astype(str).str.lower().ne("true")
    bnum = pd.to_numeric(m.batch.astype(str).str.extract(r"b(\d+)", expand=False), errors="coerce")
    full = m.label_source.astype(str).eq("fulltext_relabel")
    return ~((bnum < 50) & ~full)


def score(args) -> None:
    h = pd.read_excel(args.xlsx, sheet_name="validate", dtype=str).set_index("th")
    m = pd.read_excel(args.xlsx, sheet_name="model", dtype=str).set_index("th")
    h.index, m.index = h.index.astype(int), m.index.astype(int)
    done = h[h.topic.notna() & h.topic.str.strip().ne("")]
    split_counts = m.loc[done.index, "split"].value_counts().to_dict() if len(done) and "split" in m.columns else {}
    print(f"rows filled: {len(done)} of {len(h)}  (by split: {split_counts})")
    if done.empty:
        return
    if args.split != "all":
        if "split" not in m.columns:
            sys.exit("model sheet has no `split` column")
        keep_sp = m.loc[done.index, "split"].eq(args.split)
        done = done[keep_sp]
        print(f"filtered to split={args.split!r}: {len(done)} rows")
        if done.empty:
            return
    m = m.loc[done.index]

    ext = _load_preds(args.preds) if args.preds else None
    if ext is not None:
        common = done.index.intersection(ext.index)
        print(f"scoring external predictions {args.preds} on {len(common)}/{len(done)} filled rows")
        if len(common) == 0:
            return
        done, m, ext = done.loc[common], m.loc[common], ext.loc[common]
        if args.split == "all" and "split" in m.columns and m.split.nunique() > 1:
            print("  NOTE: includes both `cal` and `test` rows; pass `--split test` for strictly held-out evaluation.")
    w = m.weight.astype(float)

    print(f"{'field':18}{'agree':>8}{'weighted':>10}{'n':>6}")
    for col in ["topic", "subtopic", "topic_2", "nature", "client_sentiment"]:
        if ext is not None:
            pcol = next((c for c in (col, f"pred_{col}", f"y_{col}") if c in ext.columns), None)
            if pcol is None:
                continue
            keep = pd.Series(True, index=done.index)
            mv = ext[pcol].map(lambda x: "" if _blank(x) else str(x).strip())
        else:
            keep = pd.Series(True, index=done.index)
            if col == "nature":
                keep = m.mask_nature.str.lower().ne("true")
            if col == "subtopic":
                keep = m.mask_subtopic_new.str.lower().ne("true")
            mv = m[col].map(lambda x: "" if _blank(x) else str(x).strip())
        hv = done[col].map(lambda x: "" if _blank(x) else str(x).strip())
        ok = (hv == mv)[keep]
        if ok.size:
            print(f"{col:18}{ok.mean():>8.0%}{np.average(ok, weights=w[keep]):>10.0%}{ok.size:>6}")

    msig = m.signals.fillna("").str.split(";")
    rows = []
    for sg in CHECK_SIGNALS:
        hy = done[sg].map(_yn)
        if ext is not None:
            my = _pred_signal_series(ext, sg, done.index)
            if my is None:
                rows.append({"signal": sg, "human_Y": int(hy.sum()), "model_Y": None, "both": None,
                             "recall": None, "precision": None, "w_recall": None, "w_precision": None})
                continue
            keep = pd.Series(True, index=done.index)
        else:
            if sg == "churn_threat":       # v2 never asked: report the human rate only
                rows.append({"signal": sg, "human_Y": int(hy.sum()), "model_Y": None, "both": None,
                             "recall": None, "precision": None, "w_recall": None, "w_precision": None})
                continue
            my = msig.map(lambda x: sg in x)
            keep = pd.Series(True, index=done.index)
            if sg == "notice_period_dispute":
                keep = m.mask_notice_period_dispute.str.lower().ne("true")
            elif sg == "competitor_or_insourcing":
                keep = _competitor_mask_v2(m)
        hy, my, ww = hy[keep], my[keep], w[keep]
        tp = hy & my
        rows.append({"signal": sg, "human_Y": int(hy.sum()), "model_Y": int(my.sum()), "both": int(tp.sum()),
                     "recall": tp.sum() / hy.sum() if hy.sum() else None,
                     "precision": tp.sum() / my.sum() if my.sum() else None,
                     "w_recall": ww[tp].sum() / ww[hy].sum() if hy.sum() else None,
                     "w_precision": ww[tp].sum() / ww[my].sum() if my.sum() else None})

    hf = done[FRICTION_SIGNALS].apply(lambda r: r.map(_yn).any(), axis=1)
    if ext is not None:
        mf = None
        for col in ("any_client_friction", "y_any_client_friction", "pred_any_client_friction"):
            if col in ext.columns and not ext[col].reindex(done.index).isna().all():
                mf = ext[col].reindex(done.index).map(
                    lambda v: v is True or str(v).strip().upper() in ("Y", "TRUE", "1")
                )
                break
        if mf is None and "signals" in ext.columns:
            mf = ext["signals"].reindex(done.index).map(
                lambda x: any_client_friction(list(x) if isinstance(x, (list, tuple, np.ndarray))
                                              else [p for p in str(x or "").split(";") if p])
            )
        elif mf is None:
            parts = [_pred_signal_series(ext, sg, done.index) for sg in FRICTION_SIGNALS]
            parts = [p for p in parts if p is not None]
            mf = pd.concat(parts, axis=1).any(axis=1) if parts else None
    else:
        mf = msig.map(any_client_friction)
    if mf is not None:
        tp = hf & mf
        rows.append({"signal": "any_client_friction", "human_Y": int(hf.sum()), "model_Y": int(mf.sum()),
                     "both": int(tp.sum()), "recall": tp.sum() / hf.sum() if hf.sum() else None,
                     "precision": tp.sum() / mf.sum() if mf.sum() else None,
                     "w_recall": w[tp].sum() / w[hf].sum() if hf.sum() else None,
                     "w_precision": w[tp].sum() / w[mf].sum() if mf.sum() else None})
    print(pd.DataFrame(rows).round(2).to_string(index=False))

    for c, sg in DETAIL.items():
        on = done[sg].map(_yn)
        missing = int((on & done[c].map(_blank)).sum())
        extra = int((~on & ~done[c].map(_blank)).sum())
        extra_info = ""
        src = ext if ext is not None else m
        pcol = next((k for k in (c, f"pred_{c}", f"y_{c}") if k in src.columns), None)
        if pcol is not None and on.any():
            hv = done.loc[on, c].map(lambda x: "" if _blank(x) else str(x).strip())
            mv = src.loc[on, pcol].map(lambda x: "" if _blank(x) else str(x).strip())
            both_set = (hv != "") & (mv != "")
            if both_set.any():
                extra_info = f" | model agree: {(hv[both_set] == mv[both_set]).mean():.0%} (n={int(both_set.sum())})"
        print(f"{c}: {done.loc[on, c].value_counts().to_dict()}  (missing {missing}, set without signal {extra}){extra_info}")
    print("human churn_threat by pool:", done[done.churn_threat.map(_yn)].index.map(m.pool).value_counts().to_dict())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sample")
    p.add_argument("--table", type=Path, default=TABLE)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--rare", type=int, default=28)
    p.add_argument("--common", type=int, default=10)
    p.add_argument("--hard", type=int, default=60)
    p.add_argument("--random", type=int, default=60)
    p.add_argument("--splits", default="cal,test")
    p.add_argument("--no-test-first", action="store_true", help="Do not order test-split rows ahead of cal-split rows")
    p.add_argument("--seed", type=int, default=3)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("score")
    p.add_argument("--xlsx", type=Path, default=OUT)
    p.add_argument("--split", choices=["all", "test", "cal"], default="all",
                   help="Restrict scoring to one split (use --split test for cal-calibrated models)")
    p.add_argument("--preds", type=Path, default=None,
                   help="Optional Tier 1 / Tier 2 predictions file (.parquet or .jsonl) to score against human labels")
    args = ap.parse_args()
    {"sample": sample, "score": score}[args.cmd](args)


if __name__ == "__main__":
    main()
