"""Joint Tier 1 -> Tier 2 routing & conformal calibration audit (zero retraining; reads cached R2 OOFs).

Computes on strictly held-out `test` clients (all thresholds fit strictly on `cal`):
  1. Per-signal recall & clearance comparing naive `cal` quantile vs. split-conformal finite-sample quantile
     (exposing small-n rare-signal recall under-coverage and how conformal thresholds fix it).
  2. Multiclass selective-prediction accuracy comparing naive `cutoff_for` vs. Wilson-lower-bound cutoff.
  3. TRUE joint Tier 1 clearance rate across realistic production routing policies:
       - Policy A: any_client_friction screen only (what single-target benchmarks report)
       - Policy B: churn-critical signals (any_client_friction U reduce_staff)
       - Policy C: all 14 observed signals (every signal Tier 2 confirms / extracts signal_emails for)
       - Policy D: all 14 signals U low-confidence topic / subtopic
       - Policy E: all 14 signals U low-confidence topic / subtopic / client_sentiment
  4. Causal CRM context check: reports whether `train_v1.parquet` still contains retrospective lookahead
     columns (`f_days_to_first_start`, `prospect_at_time`, `boomerang_inactive`).

Usage:
    python data_engineering/hubspot/models/audit_routing.py [--table <train_v1.parquet>] [--r2-cache <npz>]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_training_table import WORK  # noqa: E402
from schema_v3 import SIGNALS  # noqa: E402

OBS_SIGNALS = [s for s in SIGNALS if s != "churn_threat"]
SIG_LIST = OBS_SIGNALS + ["any_client_friction"]
MULTI = {
    "topic": None,
    "subtopic": "mask_subtopic_new",
    "nature": "mask_nature",
    "client_sentiment": None,
}
SIGNAL_MASK = {
    "notice_period_dispute": "mask_notice_period_dispute",
    "competitor_or_insourcing": "mask_competitor_or_insourcing",
}


def signal_threshold(pos_scores: np.ndarray, target_recall: float, mode: str = "conformal") -> float:
    """Compute score threshold on calibration positives to achieve >= target_recall.

    - naive:     np.quantile(pos_scores, 1 - target_recall)
    - conformal: split-conformal order statistic k = floor((n + 1) * alpha) - 1 (0-indexed),
                 clamped to min(pos_scores) when (n + 1) * alpha < 1.
    - conservative: one-step tighter than conformal for small-n client-clustered rare signals
                    (uses max(0, floor((n + 1) * alpha) - 2) when n < 60).
    """
    s = np.sort(pos_scores)
    n = len(s)
    if n == 0:
        return float("-inf")
    alpha = 1.0 - target_recall
    if mode == "naive":
        return float(np.quantile(s, alpha))
    k = int(math.floor((n + 1) * alpha)) - 1
    if mode == "conservative" and n < 60:
        k -= 1
    if k < 0:
        # Finite-sample guarantee cannot reject even the lowest cal positive
        return float(s[0])
    return float(s[min(k, n - 1)])


def multiclass_cutoff(correct: np.ndarray, conf: np.ndarray, target: float, z: float = 0.0) -> float:
    """Lowest confidence threshold whose cumulative accepted accuracy (or Wilson lower bound when z > 0) >= target."""
    o = np.argsort(-conf)
    n = np.arange(1, len(o) + 1, dtype=np.float64)
    p = np.cumsum(correct[o]) / n
    if z > 0.0:
        # One-sided Wilson lower bound at confidence Phi(z) (e.g. z=1.28 -> 90%, z=1.645 -> 95%)
        z2 = z * z
        denom = 1.0 + z2 / n
        center = p + z2 / (2.0 * n)
        half = z * np.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)
        lb = (center - half) / denom
        ok = np.where(lb >= target)[0]
    else:
        ok = np.where(p >= target)[0]
    return float(conf[o][ok.max()]) if len(ok) else float("inf")


def audit(table_path: Path, r2_cache: Path, target_recall: float = 0.95, mc_target: float = 0.90,
          out_json: Path | None = None) -> dict:
    df = pd.read_parquet(table_path)
    z = np.load(r2_cache, allow_pickle=False)
    tids = df["thread_id"].to_numpy(dtype=np.int64)
    if not np.array_equal(z["thread_id"], tids):
        raise ValueError(f"{r2_cache} thread_id alignment does not match {table_path}")

    ca = (df.split == "cal").to_numpy()
    te = (df.split == "test").to_numpy()
    unmasked = (~df.mask_signals).to_numpy()

    # 1. Causal CRM context check
    non_causal_statuses = {"prospect_at_time", "boomerang_inactive", "never_staffed"}
    pit_vals = set(df["f_client_status_pit"].dropna().astype(str).unique()) if "f_client_status_pit" in df.columns else set()
    leak_report = {
        "has_f_days_to_first_start": "f_days_to_first_start" in df.columns,
        "has_f_capped_at_export": "f_capped_at_export" in df.columns,
        "non_causal_statuses_present": sorted(pit_vals & non_causal_statuses),
        "non_causal_rows": int(df["f_client_status_pit"].isin(non_causal_statuses).sum()) if "f_client_status_pit" in df.columns else 0,
        "crm_header_has_first_start_days": int(df["crm_header"].fillna("").str.contains("FIRST_STAFF_START_IN_DAYS").sum()) if "crm_header" in df.columns else 0,
    }

    print("=== 1. CAUSAL CRM CONTEXT CHECK ===")
    print(json.dumps(leak_report, indent=2))

    # 2. Per-signal calibration: naive vs conformal vs conservative
    print(f"\n=== 2. PER-SIGNAL CALIBRATION ON TEST (target recall = {target_recall:.0%}; thresholds from CAL) ===")
    print(f"{'signal':26}{'cal+':>5}{'te+':>5}{'AUC':>7} | {'naive_clr':>9}{'rec':>7} | {'conf_clr':>9}{'rec':>7} | {'cons_clr':>9}{'rec':>7}")
    sig_thrs: dict[str, dict[str, float]] = {"naive": {}, "conformal": {}, "conservative": {}}
    sig_summary = {}
    for s in SIG_LIST:
        keep = unmasked & (~df[SIGNAL_MASK[s]].to_numpy() if s in SIGNAL_MASK else True)
        y = df[f"y_{s}"].astype(int).to_numpy()
        sc = z[f"sig_{s}"].astype(np.float64)
        c, t = ca & keep, te & keep
        auc = float(roc_auc_score(y[t], sc[t]))
        row = {"cal_pos": int(y[c].sum()), "test_pos": int(y[t].sum()), "auc": round(auc, 4)}
        parts = [f"{s:26}{row['cal_pos']:>5}{row['test_pos']:>5}{auc:>7.3f}"]
        for mode in ("naive", "conformal", "conservative"):
            thr = signal_threshold(sc[c & (y == 1)], target_recall, mode=mode)
            sig_thrs[mode][s] = thr
            clr = float((sc[t] < thr).mean())
            rec = float((sc[t & (y == 1)] >= thr).mean()) if y[t].sum() else float("nan")
            row[f"{mode}_clear"] = round(clr, 4)
            row[f"{mode}_rec"] = round(rec, 4)
            parts.append(f"{clr:>9.1%}{rec:>7.1%}")
        sig_summary[s] = row
        print(" | ".join(parts))

    # 3. Multiclass selective prediction: naive vs Wilson lower bound (z=1.28 ~ 90% 1-sided)
    print(f"\n=== 3. MULTICLASS SELECTIVE PREDICTION ON TEST (target acc = {mc_target:.0%}; cutoffs from CAL) ===")
    print(f"{'field':18}{'agree':>7} | {'naive_kept':>10}{'acc':>7} | {'wilson_kept':>11}{'acc':>7}")
    mc_cuts: dict[str, dict[str, float]] = {"naive": {}, "wilson": {}}
    mc_confs: dict[str, np.ndarray] = {}
    mc_summary = {}
    for lab, mcol in MULTI.items():
        keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
        y_str = df[f"y_{lab}"].astype(str).to_numpy()
        classes = list(z[f"cls_{lab}"])
        c2i = {c: i for i, c in enumerate(classes)}
        p = z[f"mc_{lab}"].astype(np.float64)
        conf = p.max(axis=1)
        pred = p.argmax(axis=1)
        mc_confs[lab] = conf

        c_idx = np.where(ca & keep)[0]
        t_idx = np.where(te & keep)[0]
        c_ok = np.array([v in c2i for v in y_str[c_idx]])
        t_ok = np.array([v in c2i for v in y_str[t_idx]])
        c_idx, t_idx = c_idx[c_ok], t_idx[t_ok]
        yc = np.array([c2i[v] for v in y_str[c_idx]], dtype=np.int32)
        yt = np.array([c2i[v] for v in y_str[t_idx]], dtype=np.int32)
        cc = (pred[c_idx] == yc).astype(np.float64)
        tc = (pred[t_idx] == yt).astype(np.float64)

        cut_n = multiclass_cutoff(cc, conf[c_idx], mc_target, z=0.0)
        cut_w = multiclass_cutoff(cc, conf[c_idx], mc_target, z=1.28)
        mc_cuts["naive"][lab] = cut_n
        mc_cuts["wilson"][lab] = cut_w

        kn = conf[t_idx] >= cut_n
        kw = conf[t_idx] >= cut_w
        acc_n = float(tc[kn].mean()) if kn.any() else float("nan")
        acc_w = float(tc[kw].mean()) if kw.any() else float("nan")
        mc_summary[lab] = {
            "agree": round(float(tc.mean()), 4),
            "naive_kept": round(float(kn.mean()), 4), "naive_acc": round(acc_n, 4),
            "wilson_kept": round(float(kw.mean()), 4), "wilson_acc": round(acc_w, 4),
        }
        print(f"{lab:18}{tc.mean():>7.1%} | {kn.mean():>10.1%}{acc_n:>7.1%} | {kw.mean():>11.1%}{acc_w:>7.1%}")

    # 4. Joint Tier 1 -> Tier 2 routing rates on unmasked TEST threads
    t_eval = te & unmasked
    y_any_sig = np.any([df[f"y_{s}"].astype(int).to_numpy() == 1 for s in OBS_SIGNALS], axis=0)
    y_any_fric = df["y_any_client_friction"].astype(int).to_numpy() == 1
    y_red = df["y_reduce_staff"].astype(int).to_numpy() == 1

    print(f"\n=== 4. JOINT TIER 1 -> TIER 2 ROUTING ON TEST (n={int(t_eval.sum()):,} unmasked threads) ===")
    print(f"Prevalence on test: any_client_friction={y_any_fric[t_eval].mean():.1%}, "
          f"any_signal(14)={y_any_sig[t_eval].mean():.1%}, routine(0 signals)={(~y_any_sig[t_eval]).mean():.1%}")
    print(f"{'policy':48}{'mode':10}{'clear%':>8}{'route%':>8}{'fric_rec':>9}{'red_rec':>8}{'any14_rec':>10}")

    policies_out = {}
    for mode in ("naive", "conformal"):
        mc_mode = "naive" if mode == "naive" else "wilson"
        flag_fric = z["sig_any_client_friction"] >= sig_thrs[mode]["any_client_friction"]
        flag_red = z["sig_reduce_staff"] >= sig_thrs[mode]["reduce_staff"]
        flag_all14 = np.any([z[f"sig_{s}"] >= sig_thrs[mode][s] for s in OBS_SIGNALS], axis=0) | flag_fric
        flag_topic = mc_confs["topic"] < mc_cuts[mc_mode]["topic"]
        flag_sub = mc_confs["subtopic"] < mc_cuts[mc_mode]["subtopic"]
        flag_sent = mc_confs["client_sentiment"] < mc_cuts[mc_mode]["client_sentiment"]

        policy_defs = [
            ("A: any_client_friction only", flag_fric),
            ("B: friction U reduce_staff", flag_fric | flag_red),
            ("C: all 14 signals (full Tier 2 coverage)", flag_all14),
            ("D: all 14 signals U low-conf topic/subtopic", flag_all14 | flag_topic | flag_sub),
            ("E: all 14 signals U topic/subtopic/sentiment", flag_all14 | flag_topic | flag_sub | flag_sent),
        ]
        for pname, routed in policy_defs:
            r_te = routed[t_eval]
            clr = float((~r_te).mean())
            rt = float(r_te.mean())
            fr = float(routed[t_eval & y_any_fric].mean())
            rr = float(routed[t_eval & y_red].mean())
            ar = float(routed[t_eval & y_any_sig].mean())
            policies_out[f"{mode}|{pname}"] = {
                "clear_rate": round(clr, 4), "route_rate": round(rt, 4),
                "friction_recall": round(fr, 4), "reduce_staff_recall": round(rr, 4),
                "any14_signal_recall": round(ar, 4),
            }
            print(f"{pname:48}{mode:10}{clr:>8.1%}{rt:>8.1%}{fr:>9.1%}{rr:>8.1%}{ar:>10.1%}")

    report = {
        "table": str(table_path),
        "r2_cache": str(r2_cache),
        "target_recall": target_recall,
        "mc_target": mc_target,
        "causal_crm_check": leak_report,
        "signals": sig_summary,
        "multiclass": mc_summary,
        "joint_policies": policies_out,
    }
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nwrote {out_json}")
    return report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", type=Path, default=WORK / "datasets" / "train_v1.parquet")
    ap.add_argument("--r2-cache", type=Path, default=WORK / "models" / "cache_fullctx" / "r2_stage1_oof_v1.npz")
    ap.add_argument("--target-recall", type=float, default=0.95)
    ap.add_argument("--mc-target", type=float, default=0.90)
    ap.add_argument("--out", type=Path, default=WORK / "models" / "routing_audit_r2.json")
    args = ap.parse_args()
    audit(args.table, args.r2_cache, args.target_recall, args.mc_target, args.out)


if __name__ == "__main__":
    main()
