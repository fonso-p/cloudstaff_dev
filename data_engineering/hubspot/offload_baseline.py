"""Offload baseline: TF-IDF + logistic regression per label, trained on the full run's LLM labels and
evaluated on held-out clients. Reports agreement with the LLM and how many threads a classifier could keep
at a 90% / 95% agreement target, plus a recall-tuned screen for each signal.

Usage: python data_engineering/hubspot/offload_baseline.py <full_run>   (reads batches/ and out/; ~10+ min)
See ML_TRANSITION_PLAN.md, "Early baseline"."""
import sys, json, ast
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupShuffleSplit
from sklearn.metrics import roc_auc_score
from scipy.sparse import hstack, csr_matrix

run = Path(sys.argv[1])
rows = []
for o in sorted((run / "out").glob("b*.jsonl")):
    labs = {json.loads(l)["th"]: json.loads(l) for l in open(o, encoding="utf-8") if l.strip()}
    for l in open(run / "batches" / o.name, encoding="utf-8"):
        if not l.strip():
            continue
        d = json.loads(l)
        th = int(d["th"])
        if th not in labs:
            continue
        msgs = d["messages"]
        if isinstance(msgs, str):
            try:
                msgs = ast.literal_eval(msgs)
            except Exception:
                msgs = [{"from": "", "text": msgs}]
        parts = [f"SUBJ {d.get('subjects','')}", f"NOTE {d.get('note') or 'none'}"]
        for i, m in enumerate(msgs):
            side = str(m.get("from", "")).split("(")[0].strip().replace(" ", "_").upper() or "UNK"
            tag = "LAST_" if i == len(msgs) - 1 else ""
            parts.append(f"{tag}FROM_{side} {m.get('text','')}")
        rows.append({"th": th, "client": d.get("client") or "?", "text": "\n".join(parts),
                     "n_msgs": len(msgs), **labs[th]})
df = pd.DataFrame(rows)
print(f"threads: {len(df):,}  clients: {df.client.nunique():,}")

tr, te = next(GroupShuffleSplit(n_splits=1, test_size=0.2, random_state=0).split(df, groups=df.client))
vec = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=300_000, sublinear_tf=True,
                      token_pattern=r"(?u)\b\w[\w_]+\b")
X = vec.fit_transform(df.text)
num = csr_matrix(np.log1p(df[["n_msgs"]].values))
X = hstack([X, num]).tocsr()
Xtr, Xte = X[tr], X[te]

def cov_at(correct, conf, target):
    o = np.argsort(-conf)
    acc = np.cumsum(correct[o]) / np.arange(1, len(o) + 1)
    ok = np.where(acc >= target)[0]
    return (ok.max() + 1) / len(o) if len(ok) else 0.0

print("\nMULTI-CLASS (agreement with LLM on held-out clients)")
print(f"{'label':18}{'classes':>8}{'agree':>8}{'cov@90%':>9}{'cov@95%':>9}")
res = {}
for lab in ["topic", "subtopic", "stage", "nature", "outcome", "client_sentiment"]:
    y = df[lab].fillna("none").astype(str).values
    if lab == "subtopic":
        y = (df.topic.astype(str) + "/" + df.subtopic.astype(str)).values
    m = LogisticRegression(C=4, max_iter=2000, class_weight=None)
    m.fit(Xtr, y[tr])
    p = m.predict_proba(Xte)
    pred = m.classes_[p.argmax(1)]
    correct = (pred == y[te]).astype(float)
    conf = p.max(1)
    res[lab] = (cov_at(correct, conf, .90), cov_at(correct, conf, .95))
    print(f"{lab:18}{len(set(y)):>8}{correct.mean():>8.1%}{res[lab][0]:>9.1%}{res[lab][1]:>9.1%}")

print("\nSIGNALS (screen: share of threads the classifier can clear as 'no signal' keeping 95% / 99% of LLM positives)")
print(f"{'signal':26}{'rate':>7}{'AUC':>7}{'clear@95':>10}{'clear@99':>10}")
sigs = ['complaint', 'escalation_to_management', 'praise', 'add_staff', 'replacement_staff', 'reduce_staff',
        'price_or_cost_pushback', 'payment_problem', 'staff_performance_issue', 'staff_attendance_issue',
        'urgent_request', 'staff_concern', 'competitor_or_insourcing']
any_neg_scores = []
for s in sigs:
    y = df.signals.apply(lambda v: s in (v or [])).astype(int).values
    if y[tr].sum() < 5:
        continue
    m = LogisticRegression(C=4, max_iter=2000, class_weight="balanced")
    m.fit(Xtr, y[tr])
    sc = m.predict_proba(Xte)[:, 1]
    yt = y[te]
    auc = roc_auc_score(yt, sc) if 0 < yt.sum() < len(yt) else float("nan")
    out = []
    for rec in (.95, .99):
        thr = np.quantile(sc[yt == 1], 1 - rec) if yt.sum() else 1
        out.append((sc < thr).mean())
    any_neg_scores.append((s, sc, yt))
    print(f"{s:26}{y.mean():>7.1%}{auc:>7.3f}{out[0]:>10.1%}{out[1]:>10.1%}")

# combined churn-signal screen: a thread is cleared only if every churn signal clears at 95% recall
churn = ['complaint', 'escalation_to_management', 'reduce_staff', 'price_or_cost_pushback', 'payment_problem',
         'competitor_or_insourcing', 'staff_concern']
flag = np.zeros(len(te), bool)
for s, sc, yt in any_neg_scores:
    if s in churn and yt.sum():
        thr = np.quantile(sc[yt == 1], .05)
        flag |= sc >= thr
print(f"\nthreads cleared of ALL churn signals at 95% recall each: {(~flag).mean():.1%}")
print(f"test threads: {len(te):,}")
