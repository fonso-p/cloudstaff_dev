"""Offload baseline (leak-free): TF-IDF + logistic regression per label on work/datasets/train_v1.parquet.

Fixes over the first version (PLAN.md Step 4 / WS 4.1):
  - reads train_v1.parquet (full text + CRM header, from build_training_table.py), not the stale batches/ digests
  - the TF-IDF vocabulary and IDF are fitted on the TRAIN split only (it was fitted on every thread before the
    split, so test-client words shaped the features)
  - 3-way client-grouped split: models fit on train, thresholds / confidence cutoffs chosen on cal, every number
    reported on test (it used one 80/20 split and tuned thresholds on the test set itself)
  - label masks respected: signal targets drop mask_signals rows (digest hid messages), notice_period_dispute
    only b339+, competitor_or_insourcing not b000-b049, nature not b000-b119
  - --no-holdout leaves temporal_holdout threads out of train / cal (default: kept; they are reported separately)

Reports agreement with the LLM labels per multi-class field and the share of threads it could keep at a 90% / 95%
agreement target (cutoff from cal), and per signal the AUC and the share of test threads cleared as "no signal"
while keeping 95% / 99% of positives (threshold from cal), plus the any_client_friction screen.

    python data_engineering/hubspot/offload_baseline.py [--table <train_v1.parquet>] [--no-holdout]

See PLAN.md, "Step 4 — Leak-Free Baseline". CPU only, ~10+ min.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_training_table import WORK  # noqa: E402
from schema_v3 import SIGNALS  # noqa: E402

MULTI = {"topic": None, "subtopic": "mask_subtopic_new", "nature": "mask_nature", "client_sentiment": None}
SIGNAL_MASK = {"notice_period_dispute": "mask_notice_period_dispute",
               "competitor_or_insourcing": "mask_competitor_or_insourcing"}
NUM = ["f_messages", "f_client_msgs", "f_cs_msgs", "f_words_client", "f_complaint_kw", "f_apologies",
       "f_reply_pairs", "f_staff_linked", "f_active_headcount", "f_tenure_months"]


def cutoff_for(correct: np.ndarray, conf: np.ndarray, target: float) -> float:
    """The lowest confidence at which the accepted (conf >= cutoff) share is still >= target accurate."""
    o = np.argsort(-conf)
    acc = np.cumsum(correct[o]) / np.arange(1, len(o) + 1)
    ok = np.where(acc >= target)[0]
    return conf[o][ok.max()] if len(ok) else np.inf


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", type=Path, default=WORK / "datasets" / "train_v1.parquet")
    ap.add_argument("--no-holdout", action="store_true", help="drop temporal_holdout threads from train / cal")
    args = ap.parse_args()

    df = pd.read_parquet(args.table)
    fit = df.split.isin(["train", "cal"]) & ~(args.no_holdout & df.temporal_holdout)
    tr = (df.split == "train") & fit
    ca = (df.split == "cal") & fit
    te = df.split == "test"
    print(f"threads: train {tr.sum():,}  cal {ca.sum():,}  test {te.sum():,}  (clients "
          f"{df[tr].client.nunique()}/{df[ca].client.nunique()}/{df[te].client.nunique()})")

    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=300_000, sublinear_tf=True,
                          token_pattern=r"(?u)\b\w[\w_]+\b")
    vec.fit(df.text[tr])                                 # train only: no test vocabulary / IDF
    num = csr_matrix(np.log1p(df[NUM].astype(float).fillna(0).clip(lower=0).to_numpy()))
    X = hstack([vec.transform(df.text), num]).tocsr()

    print("\nMULTI-CLASS (agreement with the LLM on test clients; cutoffs chosen on cal)")
    print(f"{'label':18}{'classes':>8}{'agree':>8}{'kept@90%':>10}{'acc':>7}{'kept@95%':>10}{'acc':>7}")
    for lab, mcol in MULTI.items():
        keep = df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)
        y = df[f"y_{lab}"].astype(str).to_numpy()
        a, c, t = (tr & keep).to_numpy(), (ca & keep).to_numpy(), (te & keep).to_numpy()
        m = LogisticRegression(C=4, max_iter=2000).fit(X[a], y[a])
        out = []
        for idx in (c, t):
            p = m.predict_proba(X[idx])
            out.append(((m.classes_[p.argmax(1)] == y[idx]).astype(float), p.max(1)))
        (cc, cconf), (tc, tconf) = out
        line = f"{lab:18}{len(m.classes_):>8}{tc.mean():>8.1%}"
        for target in (.90, .95):
            k = tconf >= cutoff_for(cc, cconf, target)
            line += f"{k.mean():>10.1%}{(tc[k].mean() if k.any() else float('nan')):>7.1%}"
        print(line)

    print("\nSIGNALS (screen: test threads cleared as 'no signal'; threshold set on cal to keep 95% / 99% of positives)")
    print(f"{'signal':26}{'rate':>7}{'AUC':>7}{'clear@95':>10}{'rec@95':>8}{'clear@99':>10}{'rec@99':>8}")
    for s in [x for x in SIGNALS if x != "churn_threat"] + ["any_client_friction"]:
        keep = ~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)
        y = df[f"y_{s}"].astype(int).to_numpy()
        a, c, t = (tr & keep).to_numpy(), (ca & keep).to_numpy(), (te & keep).to_numpy()
        if y[a].sum() < 5 or y[c].sum() < 2 or y[t].sum() < 2:
            print(f"{s:26}  too few positives (train {y[a].sum()}, cal {y[c].sum()}, test {y[t].sum()})")
            continue
        m = LogisticRegression(C=4, max_iter=2000, class_weight="balanced").fit(X[a], y[a])
        sc_c, sc_t = m.predict_proba(X[c])[:, 1], m.predict_proba(X[t])[:, 1]
        line = f"{s:26}{y[keep.to_numpy()].mean():>7.1%}{roc_auc_score(y[t], sc_t):>7.3f}"
        for rec in (.95, .99):
            thr = np.quantile(sc_c[y[c] == 1], 1 - rec)
            line += f"{(sc_t < thr).mean():>10.1%}{(sc_t[y[t] == 1] >= thr).mean():>8.1%}"
        print(line)
    if (te & df.temporal_holdout).any():
        print(f"\ntest threads in the temporal holdout: {(te & df.temporal_holdout).sum():,} (report them separately "
              "in Tier 1 once trained)")


if __name__ == "__main__":
    main()
