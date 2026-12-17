"""Step 5: Hybrid Propensity Models (>=15 positives) + Weighted Gower Lookalike Matcher (all 3 ICPs).

Part A — Propensity Models (strictly gated by MIN_POSITIVES_FOR_MODEL = 15):
  - Regularized Logistic Regression (C=0.5, OHE min_frequency=15) with 5-fold Stratified / StratifiedGroupKFold CV.
  - LightGBM benchmark under identical CV folds (when lightgbm is installed) for model-check transparency.
  - Plain-English `*_why` driver explanations (log-odds vs typical client, matching Client Propensity).
  - Reusable ICP Profile Scorecard (1-3 -> 5+ 12m & 24m) for future New Logo / prospect scoring.

Part B — Weighted Gower Lookalike Matcher (works for ALL 3 cohorts, including rare 1-3 -> 20+ winners):
  - Pairwise missing-safe Gower similarity between every current active client (1-3 and 5-9 bands) and
    confirmed historical winners (<=24m, 2021+), spanning Core traits + Enriched Size Layer (when known).
  - Returns 0-100 match score (top-K mean to handle multi-modal ICP archetypes), tier, matching traits,
    and top 3 closest historical twin clients.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

import config

try:
    import lightgbm as lgb
    HAS_LGBM = True
except Exception:
    HAS_LGBM = False

# Core Layer model inputs (100% historical coverage, zero survivorship bias; Brand excluded)
C13_CAT = ["industry_fit", "country", "custom_division_grp", "start_jp_category_grp"]
C13_NUM = ["seats_d60", "n_depts_cur", "added_seat_in_60d", "early_leaver_in_60d"]

C59_CAT = ["industry_fit", "country", "custom_division_grp", "start_jp_category_grp"]
C59_NUM = ["log_seats", "age_years", "months_in_5_9", "seat_change_180d", "hires_180d", "replacements_180d", "n_depts_cur"]


# ================================================================ Propensity helpers
def _lr_pipe(num: list[str], cat: list[str]) -> Pipeline:
    steps = []
    if num:
        steps.append(("num", StandardScaler(), num))
    if cat:
        steps.append(
            ("cat", OneHotEncoder(handle_unknown="infrequent_if_exist", min_frequency=config.PS_MIN_LEVEL_N), cat)
        )
    return Pipeline([
        ("pre", ColumnTransformer(steps)),
        ("lr", LogisticRegression(C=config.PS_C, max_iter=5000)),
    ])


def _lgbm_cv_auc(X: pd.DataFrame, y: pd.Series, num: list[str], cat: list[str], cv, groups=None) -> float:
    if not HAS_LGBM:
        return np.nan
    Xl = X.copy()
    for c in cat:
        Xl[c] = Xl[c].astype("category")
    model = lgb.LGBMClassifier(
        n_estimators=120,
        learning_rate=0.04,
        num_leaves=15,
        min_child_samples=15,
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=config.RANDOM_STATE,
        verbose=-1,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p_cv = cross_val_predict(model, Xl, y, cv=cv, groups=groups, method="predict_proba")[:, 1]
    return float(roc_auc_score(y, p_cv))


def assign_band(p: np.ndarray, cuts: np.ndarray) -> pd.Series:
    return pd.Series(
        np.select([p >= cuts[1], p >= cuts[0]], ["High", "Medium"], "Low"),
        dtype="string",
    )


def band_calibration(p: np.ndarray, y: np.ndarray, cuts: np.ndarray) -> pd.DataFrame:
    df = pd.DataFrame({"band": assign_band(p, cuts), "y": y, "score": p})
    df["band"] = pd.Categorical(df["band"], categories=config.BAND_LABELS, ordered=True)
    return (
        df.groupby("band", observed=False)
        .agg(rows=("y", "size"), positives=("y", "sum"), actual_rate=("y", "mean"), avg_score=("score", "mean"))
        .reset_index()
        .round(4)
    )


def compute_factors(model: Pipeline, df: pd.DataFrame, num: list[str], cat: list[str], model_name: str) -> pd.DataFrame:
    """Partial-dependence style driver table: avg score shift (percentage points) vs overall average."""
    X = df[num + cat]
    base = float(model.predict_proba(X)[:, 1].mean())
    rows = []
    for f in cat:
        for lvl, n in X[f].value_counts().items():
            if n >= config.PS_MIN_LEVEL_N:
                Xs = X.copy()
                Xs[f] = lvl
                avg = float(model.predict_proba(Xs)[:, 1].mean())
                rows.append({
                    "model": model_name,
                    "factor": f,
                    "level": str(lvl),
                    "rows": int(n),
                    "avg_score": round(avg, 4),
                    "vs_avg_pts": round((avg - base) * 100.0, 2),
                })
    for f in num:
        for q, lbl in zip((0.1, 0.5, 0.9), ("low (10th)", "typical (median)", "high (90th)")):
            v = float(X[f].quantile(q))
            Xs = X.copy()
            Xs[f] = v
            avg = float(model.predict_proba(Xs)[:, 1].mean())
            rows.append({
                "model": model_name,
                "factor": f,
                "level": f"{lbl} = {v:.2f}",
                "rows": np.nan,
                "avg_score": round(avg, 4),
                "vs_avg_pts": round((avg - base) * 100.0, 2),
            })
    return pd.DataFrame(rows).sort_values(["factor", "vs_avg_pts"], ascending=[True, False]).reset_index(drop=True)


def _reason_label(f: str, v) -> str | None:
    if isinstance(v, str) and v in ("Other", "Unknown"):
        return None
    if f == "industry_fit":
        return f"industry: {v}"
    if f == "country":
        return f"country: {v}"
    if f == "custom_division_grp":
        return f"division: {v}"
    if f == "start_jp_category_grp":
        return f"role: {v}"
    if f == "start_top_division":
        return f"top div: {v}"
    if f == "seats_d60":
        return f"{int(round(float(v)))} starting seats" if float(v) >= 2 else None
    if f == "log_seats":
        return f"{int(round(np.expm1(float(v))))} current seats"
    if f == "n_depts_cur":
        return f"{int(round(float(v)))} depts" if float(v) >= 2 else None
    if f == "added_seat_in_60d":
        return "added seat in first 60d" if int(round(float(v))) == 1 else None
    if f == "early_leaver_in_60d":
        return "no early exit" if int(round(float(v))) == 0 else None
    if f == "seat_change_180d":
        return f"+{int(round(float(v)))} seats in 6m" if float(v) > 0 else None
    if f == "hires_180d":
        return f"{int(round(float(v)))} hires in 6m" if float(v) >= 2 else None
    if f == "replacements_180d":
        return None
    if f == "age_years":
        return f"{float(v):.1f} yrs tenure"
    if f == "months_in_5_9":
        return None
    return f"{f}: {v}"


def compute_reasons(model: Pipeline, X: pd.DataFrame, ref: dict, k: int = 2, min_logit: float = 0.05) -> pd.Series:
    """Top-k traits raising each row's log-odds above a typical client (matching Client Propensity)."""
    def _logit(p):
        pc = np.clip(p, 1e-6, 1.0 - 1e-6)
        return np.log(pc / (1.0 - pc))

    base_lo = _logit(model.predict_proba(X)[:, 1])
    contrib = {}
    for f in X.columns:
        Xr = X.copy()
        Xr[f] = ref[f]
        contrib[f] = base_lo - _logit(model.predict_proba(Xr)[:, 1])
    C = pd.DataFrame(contrib, index=X.index)

    out = []
    for idx, row in C.iterrows():
        top_f = row[row > min_logit].sort_values(ascending=False).index
        labels = []
        for f in top_f:
            lbl = _reason_label(f, X.at[idx, f])
            if lbl:
                labels.append(lbl)
            if len(labels) >= k:
                break
        out.append("; ".join(labels))
    return pd.Series(out, index=X.index, dtype="string")


def fit_propensity_model(
    df: pd.DataFrame,
    num: list[str],
    cat: list[str],
    y_col: str,
    name: str,
    groups_col: str | None = None,
    log=print,
) -> dict:
    """Fit CV-validated Logistic Regression (+ LightGBM benchmark) if n_positives >= MIN_POSITIVES_FOR_MODEL."""
    sub = df[df[y_col].notna()].copy().reset_index(drop=True)
    y = sub[y_col].astype(int)
    n_rows = int(len(sub))
    n_pos = int(y.sum())
    n_clients = int(sub["shortcode"].nunique())
    n_pos_clients = int(sub.loc[y == 1, "shortcode"].nunique())

    base_info = {
        "model": name,
        "grain": "90d snapshots (client-grouped CV)" if groups_col else "Client-level",
        "rows": n_rows,
        "unique_clients": n_clients,
        "positives": n_pos,
        "positive_clients": n_pos_clients,
        "base_rate": round(n_pos / n_rows, 4) if n_rows else np.nan,
        "fitted": False,
        "status": "",
        "cv_auc_lr": np.nan,
        "cv_auc_client_lr": np.nan,
        "cv_auc_lgbm": np.nan,
        "cut_low_med": np.nan,
        "cut_med_high": np.nan,
        "rate_low": np.nan,
        "rate_med": np.nan,
        "rate_high": np.nan,
    }

    # Gate: require >= MIN_POSITIVES_FOR_MODEL positive rows (and at least 5 distinct positive clients for 5-fold grouped CV)
    min_pos_clients = config.CV_FOLDS if groups_col else config.MIN_POSITIVES_FOR_MODEL
    if n_pos < config.MIN_POSITIVES_FOR_MODEL or n_pos_clients < min_pos_clients or n_pos == n_rows:
        base_info["status"] = f"Descriptive only (positives={n_pos}, pos_clients={n_pos_clients} < threshold)"
        log(f"[5 models] {name}: SKIPPED ({base_info['status']})")
        return {"summary": base_info, "fitted": False}

    X = sub[num + cat].copy()
    for c in cat:
        X[c] = X[c].fillna("Unknown").astype(str)
    for c in num:
        X[c] = pd.to_numeric(X[c], errors="coerce").fillna(0.0)

    if groups_col:
        groups = sub[groups_col].to_numpy()
        n_splits = min(config.CV_FOLDS, n_pos_clients)
        cv = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=config.RANDOM_STATE)
    else:
        groups = None
        cv = StratifiedKFold(n_splits=config.CV_FOLDS, shuffle=True, random_state=config.RANDOM_STATE)

    p_cv = cross_val_predict(_lr_pipe(num, cat), X, y, cv=cv, groups=groups, method="predict_proba")[:, 1]
    auc_lr = float(roc_auc_score(y, p_cv))

    # Client-level AUC (max/mean CV score per client vs ever-positive) when snapshot-level
    if groups_col:
        cl_df = pd.DataFrame({"sc": sub["shortcode"], "p": p_cv, "y": y}).groupby("sc").agg(p=("p", "mean"), y=("y", "max"))
        auc_cl = float(roc_auc_score(cl_df["y"], cl_df["p"])) if cl_df["y"].nunique() == 2 else np.nan
    else:
        auc_cl = auc_lr

    auc_lgbm = _lgbm_cv_auc(X, y, num, cat, cv=cv, groups=groups)

    model = _lr_pipe(num, cat).fit(X, y)
    cuts = np.quantile(p_cv, [1 / 3, 2 / 3])
    cal = band_calibration(p_cv, y.to_numpy(), cuts)
    fac = compute_factors(model, X, num, cat, name)

    # Reference typical client (median for num, mode for cat) for *_why explanations
    ref = {c: float(X[c].median()) for c in num}
    ref.update({c: str(X[c].mode().iat[0]) for c in cat})

    rates = cal.set_index("band")["actual_rate"].to_dict()
    base_info.update({
        "fitted": True,
        "status": "Fitted",
        "cv_auc_lr": round(auc_lr, 3),
        "cv_auc_client_lr": round(auc_cl, 3) if pd.notna(auc_cl) else np.nan,
        "cv_auc_lgbm": round(auc_lgbm, 3) if pd.notna(auc_lgbm) else np.nan,
        "cut_low_med": round(float(cuts[0]), 4),
        "cut_med_high": round(float(cuts[1]), 4),
        "rate_low": rates.get("Low", np.nan),
        "rate_med": rates.get("Medium", np.nan),
        "rate_high": rates.get("High", np.nan),
    })

    log(
        f"[5 models] {name}: n={n_rows:,} ({n_pos} pos, {base_info['base_rate']:.1%}) | "
        f"LR CV AUC={auc_lr:.3f} | LGBM CV AUC={auc_lgbm:.3f} | "
        f"bands L/M/H={rates.get('Low', 0):.1%}/{rates.get('Medium', 0):.1%}/{rates.get('High', 0):.1%}"
    )
    return {
        "summary": base_info,
        "fitted": True,
        "model": model,
        "cuts": cuts,
        "calibration": cal,
        "factors": fac,
        "ref": ref,
        "num": num,
        "cat": cat,
    }


def score_dataframe(df: pd.DataFrame, fit_obj: dict, prefix: str) -> pd.DataFrame:
    """Score a candidate DataFrame with a fitted propensity object -> p, band, why columns."""
    out = pd.DataFrame(index=df.index)
    if not fit_obj or not fit_obj.get("fitted") or df.empty:
        out[f"{prefix}_p"] = np.nan
        out[f"{prefix}_band"] = pd.NA
        out[f"{prefix}_why"] = ""
        return out
    num, cat = fit_obj["num"], fit_obj["cat"]
    X = df[num + cat].copy()
    for c in cat:
        X[c] = X[c].fillna("Unknown").astype(str)
    for c in num:
        X[c] = pd.to_numeric(X[c], errors="coerce").fillna(0.0)
    p = fit_obj["model"].predict_proba(X)[:, 1]
    out[f"{prefix}_p"] = np.round(p, 4)
    out[f"{prefix}_band"] = assign_band(p, fit_obj["cuts"]).to_numpy()
    out[f"{prefix}_why"] = compute_reasons(fit_obj["model"], X, fit_obj["ref"]).to_numpy()
    return out


# ================================================================ Weighted Gower Lookalike Matcher
TRAIT_DISPLAY = {
    "industry_group": "Industry",
    "industry_sector": "Sector",
    "custom_division": "Division",
    "country": "Country",
    "start_jp_category": "Role",
    "start_top_division": "TopDiv",
    "seats_band_num": "Seats",
    "n_depts_cur": "Depts",
    "hires_180d": "Hires6m",
    "emp_band_ord": "Size",
    "revenue_band_ord": "Rev",
}
CORE_KEYS = {"industry_group", "industry_sector", "custom_division", "country", "start_jp_category", "start_top_division", "seats_band_num", "n_depts_cur"}


def _is_valid(val, kind: str) -> bool:
    if val is None or pd.isna(val):
        return False
    if kind == "cat":
        return str(val).strip() not in ("", "Unknown", "Other", "None", "nan")
    return True


def compute_gower_lookalikes(
    candidates: pd.DataFrame,
    winners: pd.DataFrame,
    weight_spec: dict[str, tuple[str, float]],
    months_col: str,
    prefix: str,
    top_k: int = config.LOOKALIKE_TOP_K,
    min_shared_core: int = config.LOOKALIKE_MIN_SHARED_CORE,
    log=print,
) -> pd.DataFrame:
    """Pairwise missing-safe weighted Gower similarity between candidates and confirmed historical winners.

    - Handles multi-modal ICP archetypes via top-K mean similarity (instead of single-centroid averaging).
    - Automatically skips missing/Unknown Enriched Size fields without penalizing unresearched candidates.
    - Returns match score [0, 100], tier (Strong/Moderate/Low), matching_traits, and top 3 historical twins.
    """
    out_cols = [
        f"{prefix}_score",
        f"{prefix}_tier",
        f"{prefix}_n_shared_traits",
        f"{prefix}_matching_traits",
        f"{prefix}_top3_twins",
    ]
    if candidates.empty or winners.empty:
        return pd.DataFrame({c: pd.Series(dtype=object) for c in out_cols}, index=candidates.index)

    # Pre-compute numeric/ordinal ranges across combined pool (avoids division by zero)
    ranges = {}
    for feat, (kind, _) in weight_spec.items():
        if kind in ("num", "ord") and feat in candidates.columns and feat in winners.columns:
            vals = pd.concat([
                pd.to_numeric(candidates[feat], errors="coerce"),
                pd.to_numeric(winners[feat], errors="coerce"),
            ]).dropna()
            span = float(vals.max() - vals.min()) if len(vals) else 1.0
            ranges[feat] = span if span > 0 else 1.0

    # Extract winner arrays for fast inner loop
    w_recs = winners.reset_index(drop=True)
    n_w = len(w_recs)
    # Scale top-K smoothly for small rare-event winner pools (e.g. k=2 for n=8, k=3 for n=26, k=5 for n=131)
    k_eff = min(top_k, 5 if n_w >= 40 else (3 if n_w >= 15 else min(2, n_w)))

    w_sc = w_recs["shortcode"].astype(str).to_numpy()
    w_name = w_recs["client_name"].astype(str).to_numpy()
    w_months = w_recs[months_col].to_numpy() if months_col in w_recs.columns else np.full(n_w, np.nan)

    # Pre-extract feature values
    feat_list = [f for f in weight_spec if f in candidates.columns and f in w_recs.columns]
    w_vals = {f: w_recs[f].to_numpy() for f in feat_list}
    c_recs = candidates.reset_index(drop=True)
    c_vals = {f: c_recs[f].to_numpy() for f in feat_list}
    c_sc = c_recs["shortcode"].astype(str).to_numpy()

    # Nice display labels for emp_band / revenue_band
    c_emp_lbl = c_recs["emp_band"].astype(str).to_numpy() if "emp_band" in c_recs.columns else np.full(len(c_recs), "Unknown")
    c_rev_lbl = c_recs["revenue_band"].astype(str).to_numpy() if "revenue_band" in c_recs.columns else np.full(len(c_recs), "Unknown")

    scores = np.full(len(c_recs), np.nan)
    shared_ns = np.zeros(len(c_recs), dtype=int)
    match_texts = [""] * len(c_recs)
    twin_texts = [""] * len(c_recs)

    for i in range(len(c_recs)):
        sim_vec = np.full(n_w, -1.0)
        shared_core_vec = np.zeros(n_w, dtype=int)
        matched_tags_per_w: list[list[str]] = [[] for _ in range(n_w)]

        num_w_sum = np.zeros(n_w, dtype=float)
        den_w_sum = np.zeros(n_w, dtype=float)

        for f in feat_list:
            kind, wt = weight_spec[f]
            cv = c_vals[f][i]
            if not _is_valid(cv, kind):
                continue
            wv_arr = w_vals[f]
            is_core = f in CORE_KEYS

            if kind == "cat":
                cv_s = str(cv)
                for j in range(n_w):
                    wv = wv_arr[j]
                    if not _is_valid(wv, "cat"):
                        continue
                    den_w_sum[j] += wt
                    if is_core:
                        shared_core_vec[j] += 1
                    if cv_s == str(wv):
                        num_w_sum[j] += wt
                        if f != "industry_sector":  # avoid duplicate label if industry_group already shown
                            matched_tags_per_w[j].append(f"{TRAIT_DISPLAY.get(f, f)}: {cv_s}")
            else:
                cf = float(cv)
                rng = ranges.get(f, 1.0)
                for j in range(n_w):
                    wv = wv_arr[j]
                    if not _is_valid(wv, kind):
                        continue
                    wf = float(wv)
                    s_val = max(0.0, 1.0 - abs(cf - wf) / rng)
                    den_w_sum[j] += wt
                    if is_core:
                        shared_core_vec[j] += 1
                    num_w_sum[j] += wt * s_val
                    if s_val >= 0.85:
                        if f == "emp_band_ord" and c_emp_lbl[i] != "Unknown":
                            matched_tags_per_w[j].append(f"Size: {c_emp_lbl[i]}")
                        elif f == "revenue_band_ord" and c_rev_lbl[i] != "Unknown":
                            matched_tags_per_w[j].append(f"Rev: {c_rev_lbl[i]}")
                        elif f == "seats_band_num":
                            matched_tags_per_w[j].append(f"Seats: {int(round(cf))}")

        # Exclude self-match if a historical winner happens to also be in the current active list
        valid_mask = (den_w_sum > 0) & (shared_core_vec >= min_shared_core) & (w_sc != c_sc[i])
        if not valid_mask.any():
            continue
        sim_vec[valid_mask] = num_w_sum[valid_mask] / den_w_sum[valid_mask]
        order = np.argsort(-sim_vec)
        top_idx = [j for j in order if valid_mask[j]][:k_eff]
        if not top_idx:
            continue

        top_sims = [sim_vec[j] for j in top_idx]
        scores[i] = round(100.0 * float(np.mean(top_sims)), 1)
        best_j = top_idx[0]
        shared_ns[i] = int(shared_core_vec[best_j])

        # Clean matching traits from top twin (preserve priority order, deduplicate)
        tags = list(dict.fromkeys(matched_tags_per_w[best_j]))[:5]
        match_texts[i] = "; ".join(tags)

        twins = []
        for j in top_idx[:3]:
            m_str = f"{w_months[j]:.0f}m" if pd.notna(w_months[j]) else "?"
            nm = w_name[j][:28]
            twins.append(f"{w_sc[j]} ({nm}, {m_str}, {sim_vec[j]*100:.0f}%)")
        twin_texts[i] = "; ".join(twins)

    # Tiers: Strong (top 20% and >=60), Moderate (middle and >=45), Low
    valid_scores = scores[~np.isnan(scores)]
    if len(valid_scores):
        p80 = max(60.0, float(np.nanpercentile(valid_scores, 80)))
        p40 = max(45.0, float(np.nanpercentile(valid_scores, 40)))
        tiers = np.where(
            np.isnan(scores),
            "Not Scored",
            np.where(scores >= p80, "Strong Match", np.where(scores >= p40, "Moderate Match", "Low Match")),
        )
    else:
        tiers = np.full(len(c_recs), "Not Scored")

    res = pd.DataFrame({
        f"{prefix}_score": scores,
        f"{prefix}_tier": pd.Series(tiers, dtype="string").to_numpy(),
        f"{prefix}_n_shared_traits": shared_ns,
        f"{prefix}_matching_traits": match_texts,
        f"{prefix}_top3_twins": twin_texts,
    }, index=candidates.index)

    strong_n = int((res[f"{prefix}_tier"] == "Strong Match").sum())
    log(
        f"[5 lookalikes] {prefix}: scored {int(res[f'{prefix}_score'].notna().sum())}/{len(res)} active clients "
        f"against {n_w} historical winners (Strong={strong_n}, median score={np.nanmedian(scores):.1f})"
    )
    return res


# ================================================================ Reusable ICP Profile Scorecard
def build_icp_profile_scorecard(
    cohort_1_3: pd.DataFrame,
    fit_12m: dict,
    fit_24m: dict,
    log=print,
) -> pd.DataFrame:
    """Reusable profile-level lookup table (for future New Logo / prospect scoring)."""
    prof_cols = ["industry_group", "industry_fit", "country", "custom_division_grp", "start_jp_category_grp", "seats_d60"]
    df = cohort_1_3.copy()
    agg = (
        df.groupby(prof_cols, observed=True)
        .agg(
            clients_seen=("shortcode", "size"),
            elig_12m=("elig_12m", "sum"),
            actual_5_12m=("y_5_12m", "mean"),
            elig_24m=("elig_24m", "sum"),
            actual_5_24m=("y_5_24m", "mean"),
            n_depts_cur=("n_depts_cur", "median"),
            added_seat_in_60d=("added_seat_in_60d", "median"),
            early_leaver_in_60d=("early_leaver_in_60d", "median"),
        )
        .reset_index()
    )
    s12 = score_dataframe(agg, fit_12m, "p_5_12m")
    s24 = score_dataframe(agg, fit_24m, "p_5_24m")
    out = pd.concat([agg, s12, s24], axis=1)
    out = out.rename(columns={
        "seats_d60": "starting_seats",
        "p_5_12m_p": "pred_5_12m",
        "p_5_12m_band": "band_5_12m",
        "p_5_12m_why": "why_5_12m",
        "p_5_24m_p": "pred_5_24m",
        "p_5_24m_band": "band_5_24m",
        "p_5_24m_why": "why_5_24m",
    })
    keep = [
        "industry_group",
        "country",
        "custom_division_grp",
        "start_jp_category_grp",
        "starting_seats",
        "pred_5_12m",
        "band_5_12m",
        "why_5_12m",
        "pred_5_24m",
        "band_5_24m",
        "why_5_24m",
        "clients_seen",
        "elig_12m",
        "actual_5_12m",
        "elig_24m",
        "actual_5_24m",
    ]
    out = out[keep].sort_values(["pred_5_24m", "pred_5_12m"], ascending=False, na_position="last").round(4).reset_index(drop=True)
    log(f"[5 models] reusable ICP profile scorecard: {len(out):,} profiles")
    return out


# ================================================================ Orchestrator
def run(cohorts: dict, profiles: dict, log=print) -> dict:
    c13 = cohorts["cohort_1_3"]
    c59_snaps = cohorts["cohort_5_9_snaps"]
    c59_clients = cohorts["cohort_5_9_clients"]
    cur_1_3 = cohorts["current_1_3"].copy()
    cur_5_9 = cohorts["current_5_9"].copy()

    # --- Part A: Fit propensity models across horizons (strict >=15 gate)
    model_objs: dict[str, dict] = {}
    model_summaries = []
    factor_tables = []

    for h in config.HORIZONS_MONTHS:
        # 1-3 -> 5+ (client-level)
        k5 = f"c13_to_5_{h}m"
        m5 = fit_propensity_model(c13, C13_NUM, C13_CAT, f"y_5_{h}m", f"1-3 -> 5+ ({h}m)", groups_col=None, log=log)
        model_objs[k5] = m5
        model_summaries.append(m5["summary"])
        if m5["fitted"]:
            factor_tables.append(m5["factors"])

        # 1-3 -> 20+ (client-level; expected descriptive-only <15)
        k20 = f"c13_to_20_{h}m"
        m20 = fit_propensity_model(c13, C13_NUM, C13_CAT, f"y_20_{h}m", f"1-3 -> 20+ ({h}m)", groups_col=None, log=log)
        model_objs[k20] = m20
        model_summaries.append(m20["summary"])
        if m20["fitted"]:
            factor_tables.append(m20["factors"])

        # 5-9 -> 20+ (90d snapshots, client-grouped CV)
        k59 = f"c59_to_20_{h}m"
        m59 = fit_propensity_model(
            c59_snaps, C59_NUM, C59_CAT, f"y_20_{h}m", f"5-9 -> 20+ ({h}m)", groups_col="shortcode", log=log
        )
        model_objs[k59] = m59
        model_summaries.append(m59["summary"])
        if m59["fitted"]:
            factor_tables.append(m59["factors"])

    model_checks_df = pd.DataFrame(model_summaries)
    factors_df = pd.concat(factor_tables, ignore_index=True) if factor_tables else pd.DataFrame()

    # Reusable ICP Profile Scorecard (1-3 -> 5+ 12m & 24m)
    scorecard = build_icp_profile_scorecard(c13, model_objs["c13_to_5_12m"], model_objs["c13_to_5_24m"], log=log)

    # --- Part B: Score current active clients (Propensity + Weighted Gower Lookalike Matching)
    # Historical confirmed winner pools (2021+, reached & held target within 24m)
    win_13_5 = c13[c13["months_to_5"].notna() & (c13["months_to_5"] <= 24.0)].copy()
    win_13_20 = c13[c13["months_to_20"].notna() & (c13["months_to_20"] <= 24.0)].copy()
    win_59_20 = c59_clients[c59_clients["months_to_20"].notna() & (c59_clients["months_to_20"] <= 24.0)].copy()

    # 1. Current 1-3 active clients
    p_13_12 = score_dataframe(cur_1_3, model_objs["c13_to_5_12m"], "prop_5_12m")
    p_13_24 = score_dataframe(cur_1_3, model_objs["c13_to_5_24m"], "prop_5_24m")
    lk_13_5 = compute_gower_lookalikes(cur_1_3, win_13_5, config.LOOKALIKE_WEIGHTS_1_3, "months_to_5", "lookalike_5plus", log=log)
    lk_13_20 = compute_gower_lookalikes(cur_1_3, win_13_20, config.LOOKALIKE_WEIGHTS_1_3, "months_to_20", "lookalike_20plus", log=log)

    lookalikes_1_3 = pd.concat([cur_1_3, p_13_12, p_13_24, lk_13_5, lk_13_20], axis=1)
    # Composite priority rank (blends 24m propensity percentile + 5+ lookalike score when both exist)
    p_rank = lookalikes_1_3["prop_5_24m_p"].rank(pct=True) * 100.0
    l_rank = lookalikes_1_3["lookalike_5plus_score"].fillna(0.0)
    lookalikes_1_3["combined_icp_index"] = np.round(0.5 * p_rank.fillna(l_rank) + 0.5 * l_rank, 1)
    lookalikes_1_3 = lookalikes_1_3.sort_values(
        ["ever_5plus", "combined_icp_index", "lookalike_5plus_score"], ascending=[True, False, False]
    ).reset_index(drop=True)

    # 2. Current 5-9 active clients
    p_59_12 = score_dataframe(cur_5_9, model_objs["c59_to_20_12m"], "prop_20_12m")
    p_59_24 = score_dataframe(cur_5_9, model_objs["c59_to_20_24m"], "prop_20_24m")
    lk_59_20 = compute_gower_lookalikes(cur_5_9, win_59_20, config.LOOKALIKE_WEIGHTS_5_9, "months_to_20", "lookalike_20plus", log=log)

    lookalikes_5_9 = pd.concat([cur_5_9, p_59_12, p_59_24, lk_59_20], axis=1)
    p59_rank = lookalikes_5_9["prop_20_24m_p"].rank(pct=True) * 100.0
    l59_rank = lookalikes_5_9["lookalike_20plus_score"].fillna(0.0)
    lookalikes_5_9["combined_icp_index"] = np.round(0.5 * p59_rank.fillna(l59_rank) + 0.5 * l59_rank, 1)
    lookalikes_5_9 = lookalikes_5_9.sort_values(
        ["ever_20plus", "combined_icp_index", "lookalike_20plus_score"], ascending=[True, False, False]
    ).reset_index(drop=True)

    return {
        "model_checks": model_checks_df,
        "model_factors": factors_df,
        "model_objs": model_objs,
        "icp_profile_scorecard": scorecard,
        "lookalikes_1_3": lookalikes_1_3,
        "lookalikes_5_9": lookalikes_5_9,
    }
