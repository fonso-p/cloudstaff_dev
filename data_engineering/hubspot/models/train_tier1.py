"""Tier 1 full-context LightGBM pipeline (Model 2, PLAN.md Step 5 / WS 4.2 Option 4a — Iterative Full-Context).

Iterates across 3 cumulative, strictly leak-free rounds on CPU (never prints raw text or client PII):

  Round 1 (`--round 1`): Full-Context Representation Upgrade (Zero Truncation)
    - Parses 100% of every thread into speaker-attributed full texts (full, header/subjects,
      all_client with pasted-Cloudstaff stripped, all_cs, all_staff)
    - Train-fitted multi-view TruncatedSVD (LSA) on untruncated TF-IDF (full 128 + client 64 + cs 48 + subj 32)
    - Cached BAAI/bge-small-en-v1.5 embeddings (train-fitted PCA)
    - Rich speaker-attributed structural, trajectory, and Schema-v3 domain cue features + all f_* CRM features
    - 5-fold client-grouped CV LightGBM inside TRAIN (cal kept 100% untouched for cutoffs/thresholds!)

  Round 2 (`--round 2`): Speaker-Aware Full-Context Multi-View OOF Stacking -> LightGBM
    - Adds strictly leak-free 5-fold client-grouped OOF linear probabilities from:
        * Full thread (word 1-2g + char_wb 3-5g TF-IDF)
        * Client-only (100% of client messages, word 1-2g + char_wb 3-5g TF-IDF)
        * Subject + Cloudstaff-only (word 1-2g TF-IDF)
        * Offshore-staff-only (word 1-2g TF-IDF)
        * Full 384+384 cached bge-small embeddings (linear semantic head, no PCA loss)
    - Feeds multi-view OOF log-odds + Round 1 full-context features into 5-fold client-grouped LightGBM

  Round 3 (`--round 3`): Cross-Target Meta-Stacking, Prevalence-Adaptive Regularization & Calibration
    - Stage-2 cross-target stacking (every signal/subtopic sees Stage-1 OOF probs of topic, sentiment,
      nature, and co-firing signals)
    - Topic-conditioned subtopic probability re-weighting
    - Analytical composite friction router combining direct any_client_friction with max/union/sum of
      calibrated individual friction signal probabilities
    - Prevalence-adaptive LightGBM regularization for rare signals (<2.5%) + calibrated linear/LGBM blend
      (blend weight chosen on cal, evaluated strictly on test + temporal_holdout)

    python models/train_tier1.py --round 1 [--table <train_v1.parquet>]
    python models/train_tier1.py --round 2 [--table <train_v1.parquet>]
    python models/train_tier1.py --round 3 [--table <train_v1.parquet>]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from scipy.sparse import hstack
from scipy.special import expit, logit
from sklearn.decomposition import PCA, TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.multiclass import OneVsRestClassifier

warnings.filterwarnings("ignore", category=UserWarning, module="lightgbm")
warnings.filterwarnings("ignore", category=FutureWarning)

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_training_table import WORK  # noqa: E402
from schema_v3 import FRICTION_SIGNALS, SIGNALS, SUBTOPICS  # noqa: E402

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
SIG_LIST = [x for x in SIGNALS if x != "churn_threat"] + ["any_client_friction"]
CLIENT_STANCE_SIGS = [
    "complaint", "praise", "price_or_cost_pushback", "competitor_or_insourcing",
    "notice_period_dispute", "urgent_request", "add_staff", "escalation_to_management",
    "staff_performance_issue", "staff_attendance_issue", "reduce_staff", "any_client_friction",
]
CS_EVENT_SIGS = [
    "payment_problem", "add_staff", "replacement_staff", "reduce_staff",
    "escalation_to_management", "notice_period_dispute", "any_client_friction",
]
RARE_SIGNALS = {
    "competitor_or_insourcing", "notice_period_dispute", "escalation_to_management", "staff_concern",
}
CAT_COLS = ["f_followup", "f_last_party", "f_first_party", "f_client_status_pit"]

MSG_SPLIT_RE = re.compile(r"\n(?=--- \[)")
MSG_HEADER_RE = re.compile(r"^--- \[[^\]]*\]\s+(.+?)\s+\(n=\d+\)\s*$", re.M)
PASTED_BLOCK_RE = re.compile(
    r"\[Pasted Cloudstaff email[^\]]*\].*?\[End of pasted Cloudstaff email\]"
    r"|\[This text carries a Cloudstaff signature[^\]]*\]",
    re.S | re.I,
)
SUBJ_LINE_RE = re.compile(r"^subjects:\s*(.*)$", re.M)
NOTE_LINE_RE = re.compile(r"^note:\s*(.*)$", re.M)

# Schema v3 domain lexical cue patterns (computed separately per speaker view; never leaks labels)
DOMAIN_PATTERNS: dict[str, re.Pattern] = {
    "complaint_cue": re.compile(
        r"\b(disappoint\w*|frustrat\w*|unhappy|unacceptable|dissatisf\w*|complain\w*|poor\s+(?:performance|quality|service|communication)|"
        r"let\s+down|not\s+(?:happy|satisfied|acceptable|working|good\s+enough)|still\s+(?:waiting|not|no)|chasing\s+(?:this|again|up)|"
        r"serious\s+(?:issue|concern|problem)|lack\s+of\s+(?:response|reply|update|communication))\b", re.I,
    ),
    "praise_cue": re.compile(
        r"\b(great\s+(?:asset|job|work|team|support|service)|awesome|fantastic|amazing|fabulous|outstanding|exceptional|"
        r"impressed\s+with|well\s+done|kudos|shout\s*out|pleasure\s+to\s+work|very\s+happy\s+with|thrilled|superstar|brilliant)\b", re.I,
    ),
    "thanks_only_cue": re.compile(
        r"\b(thanks\s+for\s+(?:the\s+)?(?:quick|prompt|fast|your)\s+(?:reply|response|turnaround|update|help)|thank\s+you\s+for\s+the\s+update)\b", re.I,
    ),
    "price_cue": re.compile(
        r"\b(price|pricing|rate\s+(?:increase|review|change)|fee|fees|expensive|too\s+(?:high|much|costly)|budget\s+(?:tight|constraint|cut)|"
        r"discount|overcharg\w*|billing\s+(?:error|discrepancy|issue)|pay\s*rise|salary\s+increase|cost\s+(?:increase|too))\b", re.I,
    ),
    "competitor_cue": re.compile(
        r"\b(in-?house|onshore|local\s+hire|direct\s+hire|hire\s+(?:directly|internally|locally)|buy-?out|non-?solicit|"
        r"other\s+(?:provider|agency|vendor|bpo)|another\s+(?:provider|agency|company|vendor)|competitor|absorb\w*\s+internally|"
        r"moving\s+(?:away|internally|in-?house|onshore)|different\s+(?:provider|direction|agency)|goteam|optibpo|ema|microsourcing)\b", re.I,
    ),
    "notice_cue": re.compile(
        r"\b(notice\s+period|90[- ]?day|60[- ]?day|30[- ]?day|waiv\w*\s+(?:the\s+)?notice|billable\s+notice|"
        r"termination\s+(?:notice|fee|charge|clause|terms)|early\s+termination|notice\s+(?:charge|invoice|dispute|fee))\b", re.I,
    ),
    "urgent_cue": re.compile(
        r"\b(urgent\w*|asap|a\.s\.a\.p|immediately|right\s+away|priority|critical|time[- ]?sensitive|eod\s+today|by\s+today|need\s+this\s+today)\b", re.I,
    ),
    "add_staff_cue": re.compile(
        r"\b(new\s+(?:role|position|hire|staff|headcount)|add\w*\s+(?:another|more|a\s+new|extra)\s+(?:staff|seat|role|person|member)|"
        r"additional\s+(?:staff|seat|resource|role|headcount)|expand\w*\s+(?:the\s+)?team|jr-?\d+|job\s+(?:request|order|description)|"
        r"looking\s+to\s+hire|open\s+(?:a\s+)?new\s+role|quote\s+for\s+(?:a|an|additional))\b", re.I,
    ),
    "replace_cue": re.compile(
        r"\b(replace\w*|backfill\w*|find\s+a\s+replacement|swap\s+(?:out|staff)|transition\s+to\s+a\s+new)\b", re.I,
    ),
    "reduce_cue": re.compile(
        r"\b(disengag\w*|terminat\w*|offboard\w*|let\s+(?:him|her|them|\w+)\s+go|end\w*\s+(?:the|our|this)\s+(?:contract|engagement|agreement|employment)|"
        r"cancel\w*\s+(?:the\s+)?(?:contract|engagement|seat|role)|reduc\w*\s+(?:headcount|staff|team|hours)|downsiz\w*|redundan\w*|"
        r"won'?t\s+(?:be\s+)?replac\w*|not\s+replac\w*|no\s+longer\s+(?:need|require)|last\s+day|final\s+day|wrap\s+up|cease)\b", re.I,
    ),
    "payment_cue": re.compile(
        r"\b(overdue|past\s+due|unpaid|suspend\w*|suspension|failed\s+payment|bounced|declined\s+payment|dishonour\w*|"
        r"outstanding\s+(?:invoice|balance|amount)|ar\s+team|accounts\s+receivable|remittance|wire\s+transfer|payment\s+(?:plan|reminder|failed|issue)|"
        r"credit\s+hold|final\s+notice|collection)\b", re.I,
    ),
    "perf_cue": re.compile(
        r"\b(performance|quality\s+(?:issue|concern|problem)|mistake|mistakes|errors?|inaccurat\w*|pip\b|nte\b|notice\s+to\s+explain|"
        r"warning|misconduct|behaviour|behavior|attitude|coaching|underperform\w*|not\s+meeting|kpi|incident\s+report|accuracy|slow\s+work)\b", re.I,
    ),
    "attend_cue": re.compile(
        r"\b(absen\w*|no[- ]?show|awol|sick\s+leave|unplanned\s+leave|late\b|lateness|tardi\w*|power\s+outage|internet\s+(?:outage|issue|down)|"
        r"didn'?t\s+(?:log\s+in|sign\s+in|show\s+up)|missed\s+shift|shift\s+coverage|typhoon|brownout|offline|clock\s+in)\b", re.I,
    ),
    "escalate_cue": re.compile(
        r"\b(escalat\w*|speak\s+(?:to|with)\s+(?:a|your)\s+(?:manager|director|ceo|vp|head|supervisor)|senior\s+management|"
        r"formal\s+complaint|ceo|managing\s+director|executive|leadership\s+team|cc['’]?d\s+.*(?:director|manager|ceo))\b", re.I,
    ),
    "staff_concern_cue": re.compile(
        r"\b(my\s+(?:laptop|pc|internet|pay|salary|shift|workload|manager|equipment|headset|hmo|benefits)|"
        r"unable\s+to\s+work|hardware\s+issue|internet\s+is\s+down|having\s+trouble\s+with|requesting\s+assistance|overwhelmed|burnout)\b", re.I,
    ),
    "credit_refund_cue": re.compile(
        r"\b(credit\s+note|refund|reimburse\w*|waive|adjustment|pro-?rata|overbilled|duplicate\s+charge)\b", re.I,
    ),
    "new_contact_cue": re.compile(
        r"\b(new\s+(?:point\s+of\s+contact|poc|account\s+manager|contact)|taking\s+over\s+from|handover|stepping\s+down|leaving\s+the\s+company|introducing)\b", re.I,
    ),
}


def cutoff_for(correct: np.ndarray, conf: np.ndarray, target: float) -> float:
    o = np.argsort(-conf)
    acc = np.cumsum(correct[o]) / np.arange(1, len(o) + 1)
    ok = np.where(acc >= target)[0]
    return float(conf[o][ok.max()]) if len(ok) else float("inf")


def _safe_logit(p: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    return logit(np.clip(p, eps, 1.0 - eps)).astype(np.float32)


def parse_all_threads(texts: list[str]) -> tuple[dict[str, list[str]], np.ndarray, list[str]]:
    """Parse 100% of every thread into speaker-separated untruncated texts + full-context structural/domain features.
    Never prints or logs any text content."""
    full_list: list[str] = []
    subj_list: list[str] = []
    client_list: list[str] = []
    cs_list: list[str] = []
    staff_list: list[str] = []

    pat_names = list(DOMAIN_PATTERNS.keys())
    pat_res = [DOMAIN_PATTERNS[k] for k in pat_names]

    feat_names = [
        "fc_n_msgs_parsed", "fc_n_client_parsed", "fc_n_cs_parsed", "fc_n_staff_parsed", "fc_n_other_parsed",
        "fc_client_msg_share", "fc_cs_msg_share", "fc_staff_msg_share",
        "fc_client_chars", "fc_cs_chars", "fc_staff_chars", "fc_client_char_share",
        "fc_first_client_chars", "fc_last_client_chars", "fc_client_len_trend",
        "fc_last_cs_chars", "fc_subj_chars", "fc_has_note", "fc_pasted_blocks",
        "fc_client_excl_rate", "fc_client_qmark_rate", "fc_client_caps_rate",
        "fc_client_first_half_comp", "fc_client_second_half_comp", "fc_client_comp_accel",
    ]
    for view_tag in ("cl", "cs", "st", "sb"):
        for pname in pat_names:
            feat_names.append(f"dom_{view_tag}_{pname}")

    feats = np.zeros((len(texts), len(feat_names)), dtype=np.float32)
    comp_re = DOMAIN_PATTERNS["complaint_cue"]

    for i, text in enumerate(texts):
        if not isinstance(text, str) or not text:
            full_list.append("")
            subj_list.append("")
            client_list.append("")
            cs_list.append("")
            staff_list.append("")
            continue

        parts = MSG_SPLIT_RE.split(text)
        header = parts[0]
        msgs = parts[1:]

        sm = SUBJ_LINE_RE.search(header)
        subj = sm.group(1).strip() if sm else ""
        nm = NOTE_LINE_RE.search(header)
        note = nm.group(1).strip() if nm else ""
        crm_line = header.splitlines()[0].strip() if header else ""
        subj_block = f"{crm_line}\n{subj}\n{note}".strip()

        cl_bodies: list[str] = []
        cs_bodies: list[str] = []
        st_bodies: list[str] = []
        n_other = 0
        pasted_cnt = 0

        for m in msgs:
            hm = MSG_HEADER_RE.match(m)
            if not hm:
                continue
            sender = hm.group(1).strip().lower()
            body = m[hm.end():].strip()
            if not body:
                continue
            if sender.startswith("cloudstaff staff"):
                st_bodies.append(body)
            elif sender.startswith("cloudstaff"):
                cs_bodies.append(body)
            elif sender.startswith("client"):
                pasted_found = PASTED_BLOCK_RE.findall(body)
                if pasted_found:
                    pasted_cnt += len(pasted_found)
                    cs_bodies.extend(pasted_found)
                    body_clean = PASTED_BLOCK_RE.sub(" ", body).strip()
                else:
                    body_clean = body
                if body_clean:
                    cl_bodies.append(body_clean)
            else:
                n_other += 1

        all_cl = "\n".join(cl_bodies)
        all_cs = "\n".join(cs_bodies)
        all_st = "\n".join(st_bodies)

        full_list.append(text)
        subj_list.append(subj_block)
        client_list.append(all_cl)
        cs_list.append(all_cs)
        staff_list.append(all_st)

        n_cl, n_cs, n_st = len(cl_bodies), len(cs_bodies), len(st_bodies)
        n_tot = max(1, n_cl + n_cs + n_st + n_other)
        cl_len = len(all_cl)
        cs_len = len(all_cs)
        st_len = len(all_st)
        tot_len = max(1, cl_len + cs_len + st_len)

        first_cl_len = len(cl_bodies[0]) if cl_bodies else 0
        last_cl_len = len(cl_bodies[-1]) if cl_bodies else 0
        last_cs_len = len(cs_bodies[-1]) if cs_bodies else 0

        # Punctuation & emphasis in client text
        cl_denom = max(1.0, cl_len / 100.0)
        excl_rate = all_cl.count("!") / cl_denom
        qmark_rate = all_cl.count("?") / cl_denom
        caps_words = len(re.findall(r"\b[A-Z]{3,}\b", all_cl))
        caps_rate = caps_words / cl_denom

        # Complaint trajectory: first half vs second half of client messages
        if n_cl >= 2:
            mid = n_cl // 2
            c1 = len(comp_re.findall("\n".join(cl_bodies[:mid])))
            c2 = len(comp_re.findall("\n".join(cl_bodies[mid:])))
        elif n_cl == 1:
            c1 = 0
            c2 = len(comp_re.findall(cl_bodies[0]))
        else:
            c1 = c2 = 0

        row = feats[i]
        row[0] = n_cl + n_cs + n_st + n_other
        row[1] = n_cl
        row[2] = n_cs
        row[3] = n_st
        row[4] = n_other
        row[5] = n_cl / n_tot
        row[6] = n_cs / n_tot
        row[7] = n_st / n_tot
        row[8] = np.log1p(cl_len)
        row[9] = np.log1p(cs_len)
        row[10] = np.log1p(st_len)
        row[11] = cl_len / tot_len
        row[12] = np.log1p(first_cl_len)
        row[13] = np.log1p(last_cl_len)
        row[14] = (last_cl_len + 10.0) / (first_cl_len + 10.0)
        row[15] = np.log1p(last_cs_len)
        row[16] = np.log1p(len(subj))
        row[17] = 1.0 if note else 0.0
        row[18] = float(pasted_cnt)
        row[19] = excl_rate
        row[20] = qmark_rate
        row[21] = caps_rate
        row[22] = float(c1)
        row[23] = float(c2)
        row[24] = float(c2 - c1)

        col = 25
        for txt_view in (all_cl, all_cs, all_st, subj):
            if txt_view:
                for rx in pat_res:
                    row[col] = float(len(rx.findall(txt_view)))
                    col += 1
            else:
                col += len(pat_res)

    views = {
        "full": full_list,
        "subj": subj_list,
        "client": client_list,
        "cs": cs_list,
        "staff": staff_list,
    }
    return views, feats, feat_names


def load_cached_bge(df: pd.DataFrame, models_dir: Path) -> tuple[np.ndarray, np.ndarray] | None:
    """Load cached BAAI/bge-small-en-v1.5 embeddings (full + last_client) if aligned to df."""
    p = models_dir / "emb_baai_bge_small_en_v1_5_seq256_v1.npz"
    if not p.exists():
        return None
    z = np.load(p)
    if np.array_equal(z["thread_id"], df["thread_id"].to_numpy(dtype=np.int64)):
        return z["e_full"].astype(np.float32), z["e_client"].astype(np.float32)
    return None


EXCLUDE_TAB_COLS = {"f_days_to_first_start", "f_capped_at_export"}


def build_tabular_features(df: pd.DataFrame, tr_mask: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """All causal f_* numeric/bool/categorical features + CRM/activity interaction ratios (train-fitted cats)."""
    num_cols = [c for c in df.columns if c.startswith("f_") and c not in CAT_COLS and c not in EXCLUDE_TAB_COLS]
    num_arr = np.column_stack([
        pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=np.float32)
        for c in num_cols
    ])
    names = list(num_cols)

    # Engineered ratios on f_*
    cl_m = np.maximum(1.0, pd.to_numeric(df["f_client_msgs"], errors="coerce").fillna(0).to_numpy(dtype=np.float32))
    cs_m = np.maximum(1.0, pd.to_numeric(df["f_cs_msgs"], errors="coerce").fillna(0).to_numpy(dtype=np.float32))
    hc = pd.to_numeric(df["f_active_headcount"], errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    d90 = pd.to_numeric(df["f_headcount_delta_90d"], errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    ckw = pd.to_numeric(df["f_complaint_kw"], errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    apol = pd.to_numeric(df["f_apologies"], errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    wcl = pd.to_numeric(df["f_words_client"], errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    tchars = np.log1p(pd.to_numeric(df["text_chars"], errors="coerce").fillna(0).clip(lower=0).to_numpy(dtype=np.float32))

    ratios = np.column_stack([
        ckw / cl_m,
        apol / cs_m,
        wcl / cl_m,
        d90 / np.maximum(1.0, hc),
        (hc == 0).astype(np.float32),
        tchars,
    ])
    names.extend(["r_ckw_per_cl", "r_apol_per_cs", "r_words_per_cl", "r_hc_delta_pct", "r_zero_hc", "log_text_chars"])

    cat_blocks = []
    for c in CAT_COLS:
        if c not in df.columns:
            continue
        tr_vals = sorted(df.loc[tr_mask, c].dropna().astype(str).unique().tolist())
        lut = {v: i for i, v in enumerate(tr_vals)}
        codes = df[c].astype(str).map(lut).fillna(-1).to_numpy(dtype=np.float32)[:, None]
        cat_blocks.append(codes)
        names.append(c)

    X = np.hstack([num_arr, ratios] + cat_blocks).astype(np.float32)
    return X, names


def build_lsa_features(
    views: dict[str, list[str]],
    tr_mask: np.ndarray,
    cache_path: Path,
    tids: np.ndarray,
) -> tuple[np.ndarray, list[str]]:
    """Train-fitted full-context multi-view TruncatedSVD on untruncated TF-IDF (cached to disk)."""
    if cache_path.exists():
        z = np.load(cache_path, allow_pickle=False)
        if np.array_equal(z["thread_id"], tids):
            print(f"loaded cached full-context LSA from {cache_path} ({z['X_lsa'].shape})")
            return z["X_lsa"].astype(np.float32), list(z["names"])

    t0 = time.time()
    specs = [
        ("full", 128, 150_000, (1, 2), 3),
        ("client", 64, 100_000, (1, 2), 3),
        ("cs", 48, 80_000, (1, 2), 3),
        ("subj", 32, 40_000, (1, 2), 2),
    ]
    blocks = []
    names = []
    for vname, n_comp, max_f, ngram, min_df in specs:
        t1 = time.time()
        vec = TfidfVectorizer(
            ngram_range=ngram, min_df=min_df, max_features=max_f,
            sublinear_tf=True, token_pattern=r"(?u)\b\w[\w_]+\b",
        )
        X_tr_sp = vec.fit_transform([views[vname][i] for i in np.where(tr_mask)[0]])
        X_all_sp = vec.transform(views[vname])
        svd = TruncatedSVD(n_components=n_comp, random_state=42)
        svd.fit(X_tr_sp)
        proj = svd.transform(X_all_sp).astype(np.float32)
        blocks.append(proj)
        names.extend([f"lsa_{vname}_{k}" for k in range(n_comp)])
        print(f"  LSA {vname:6s}: vocab={len(vec.vocabulary_):,} -> {n_comp} dims ({time.time()-t1:.1f}s)")

    X_lsa = np.hstack(blocks).astype(np.float32)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache_path, thread_id=tids, X_lsa=X_lsa, names=np.array(names))
    print(f"cached full-context LSA -> {cache_path} in {time.time()-t0:.1f}s")
    return X_lsa, names


def get_train_client_folds(df: pd.DataFrame, tr_mask: np.ndarray, n_splits: int = 5) -> np.ndarray:
    """Assign each TRAIN row a deterministic client-grouped fold id in [0..n_splits-1], -1 for non-train."""
    fold_id = np.full(len(df), -1, dtype=np.int32)
    tr_idx = np.where(tr_mask)[0]
    groups = df["client"].iloc[tr_idx].astype(str).to_numpy()
    gkf = GroupKFold(n_splits=n_splits)
    for f, (_, va_rel) in enumerate(gkf.split(tr_idx, groups=groups)):
        fold_id[tr_idx[va_rel]] = f
    return fold_id


def _fit_oof_linear_binary(
    X_all,
    y: np.ndarray,
    keep: np.ndarray,
    tr_mask: np.ndarray,
    fold_id: np.ndarray,
    n_splits: int = 5,
    C: float = 3.0,
) -> np.ndarray:
    """Strictly leak-free 5-fold client-grouped OOF binary probabilities on train; full-train fit on non-train."""
    probs = np.full(len(y), np.nan, dtype=np.float32)
    tr_keep = tr_mask & keep
    if y[tr_keep].sum() < 5:
        return np.zeros(len(y), dtype=np.float32)

    for f in range(n_splits):
        fit_m = tr_keep & (fold_id != f)
        val_m = tr_mask & (fold_id == f)
        if y[fit_m].sum() < 2 or not val_m.any():
            probs[val_m] = float(y[fit_m].mean()) if fit_m.any() else 0.0
            continue
        clf = LogisticRegression(C=C, solver="liblinear", max_iter=500, class_weight="balanced")
        clf.fit(X_all[fit_m], y[fit_m])
        probs[val_m] = clf.predict_proba(X_all[val_m])[:, 1].astype(np.float32)

    clf_full = LogisticRegression(C=C, solver="liblinear", max_iter=500, class_weight="balanced")
    clf_full.fit(X_all[tr_keep], y[tr_keep])
    probs[~tr_mask] = clf_full.predict_proba(X_all[~tr_mask])[:, 1].astype(np.float32)
    return np.nan_to_num(probs, nan=0.5).astype(np.float32)


def _fit_oof_linear_multiclass(
    X_all,
    y_str: np.ndarray,
    keep: np.ndarray,
    tr_mask: np.ndarray,
    fold_id: np.ndarray,
    n_splits: int = 5,
    C: float = 4.0,
) -> tuple[np.ndarray, list[str]]:
    """Strictly leak-free 5-fold client-grouped OOF multi-class probabilities (liblinear OvR -> row-normalized)."""
    tr_keep = tr_mask & keep
    classes = sorted(np.unique(y_str[tr_keep]).tolist())
    c2i = {c: i for i, c in enumerate(classes)}
    K = len(classes)
    probs = np.full((len(y_str), K), 1.0 / K, dtype=np.float32)

    for f in range(n_splits):
        fit_m = tr_keep & (fold_id != f)
        val_m = tr_mask & (fold_id == f)
        if not val_m.any():
            continue
        yf = np.array([c2i[v] for v in y_str[fit_m]], dtype=np.int32)
        present = np.unique(yf)
        clf = OneVsRestClassifier(LogisticRegression(C=C, solver="liblinear", max_iter=500), n_jobs=-1)
        clf.fit(X_all[fit_m], yf)
        pv = clf.predict_proba(X_all[val_m]).astype(np.float32)
        out_v = np.full((val_m.sum(), K), 1e-6, dtype=np.float32)
        for j, cls_idx in enumerate(present):
            out_v[:, cls_idx] = pv[:, j]
        out_v /= out_v.sum(axis=1, keepdims=True)
        probs[val_m] = out_v

    y_all_tr = np.array([c2i[v] for v in y_str[tr_keep]], dtype=np.int32)
    clf_full = OneVsRestClassifier(LogisticRegression(C=C, solver="liblinear", max_iter=500), n_jobs=-1)
    clf_full.fit(X_all[tr_keep], y_all_tr)
    p_non = clf_full.predict_proba(X_all[~tr_mask]).astype(np.float32)
    p_non /= np.maximum(p_non.sum(axis=1, keepdims=True), 1e-8)
    probs[~tr_mask] = p_non
    return probs, classes


def build_multiview_oof_features(
    df: pd.DataFrame,
    views: dict[str, list[str]],
    bge_pair: tuple[np.ndarray, np.ndarray] | None,
    tr_mask: np.ndarray,
    fold_id: np.ndarray,
    cache_path: Path,
) -> tuple[np.ndarray, list[str], dict[str, np.ndarray]]:
    """Build strictly leak-free multi-view OOF linear probability/log-odds features (cached to disk)."""
    tids = df["thread_id"].to_numpy(dtype=np.int64)
    if cache_path.exists():
        z = np.load(cache_path, allow_pickle=False)
        if np.array_equal(z["thread_id"], tids):
            print(f"loaded cached multi-view OOF features from {cache_path} ({z['X_oof'].shape})")
            raw_lin = {k[4:]: z[k] for k in z.files if k.startswith("lin_")}
            return z["X_oof"].astype(np.float32), list(z["names"]), raw_lin

    t0 = time.time()
    print("building multi-view full-context TF-IDF matrices (fit on TRAIN only) ...")
    tr_idx = np.where(tr_mask)[0]

    def _make_word_char(vname: str, max_w: int, max_c: int):
        vw = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=max_w,
                             sublinear_tf=True, token_pattern=r"(?u)\b\w[\w_]+\b")
        vw.fit([views[vname][i] for i in tr_idx])
        Xw = vw.transform(views[vname])
        if max_c > 0:
            vc = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=10,
                                 max_features=max_c, sublinear_tf=True)
            vc.fit([views[vname][i] for i in tr_idx])
            Xc = vc.transform(views[vname])
            return hstack([Xw, Xc]).tocsr()
        return Xw.tocsr()

    X_full_wc = _make_word_char("full", 250_000, 80_000)
    X_client_wc = _make_word_char("client", 150_000, 50_000)
    subj_cs = [f"{s}\n{c}" for s, c in zip(views["subj"], views["cs"])]
    vw_scs = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=120_000,
                             sublinear_tf=True, token_pattern=r"(?u)\b\w[\w_]+\b")
    vw_scs.fit([subj_cs[i] for i in tr_idx])
    X_scs = vw_scs.transform(subj_cs).tocsr()

    vw_st = TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=40_000,
                            sublinear_tf=True, token_pattern=r"(?u)\b\w[\w_]+\b")
    vw_st.fit([views["staff"][i] for i in tr_idx])
    X_staff = vw_st.transform(views["staff"]).tocsr()

    X_bge = np.hstack([bge_pair[0], bge_pair[1]]).astype(np.float32) if bge_pair is not None else None
    print(f"  TF-IDF matrices ready in {time.time()-t0:.1f}s: full={X_full_wc.shape[1]:,}, "
          f"client={X_client_wc.shape[1]:,}, subj+cs={X_scs.shape[1]:,}, staff={X_staff.shape[1]:,}")

    blocks: list[np.ndarray] = []
    names: list[str] = []
    raw_lin: dict[str, np.ndarray] = {}

    # 1. Multi-class OOF from full (word+char), subj+cs, client-only (sentiment), and bge
    for lab, mcol in MULTI.items():
        t1 = time.time()
        keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
        y_str = df[f"y_{lab}"].astype(str).to_numpy()
        p_full, cls = _fit_oof_linear_multiclass(X_full_wc, y_str, keep, tr_mask, fold_id, C=4.0)
        blocks.append(_safe_logit(p_full))
        names.extend([f"oof_full_{lab}_{c}" for c in cls])
        raw_lin[f"mc_{lab}"] = p_full

        if lab in ("topic", "nature"):
            p_scs, cls2 = _fit_oof_linear_multiclass(X_scs, y_str, keep, tr_mask, fold_id, C=3.0)
            blocks.append(_safe_logit(p_scs))
            names.extend([f"oof_scs_{lab}_{c}" for c in cls2])
        if lab == "nature":
            p_st, cls2 = _fit_oof_linear_multiclass(X_staff, y_str, keep, tr_mask, fold_id, C=2.0)
            blocks.append(_safe_logit(p_st))
            names.extend([f"oof_staff_{lab}_{c}" for c in cls2])
        if lab == "client_sentiment":
            p_cl, cls2 = _fit_oof_linear_multiclass(X_client_wc, y_str, keep, tr_mask, fold_id, C=3.0)
            blocks.append(_safe_logit(p_cl))
            names.extend([f"oof_cl_{lab}_{c}" for c in cls2])
        if X_bge is not None and lab in ("topic", "nature", "client_sentiment"):
            p_bg, cls2 = _fit_oof_linear_multiclass(X_bge, y_str, keep, tr_mask, fold_id, C=4.0)
            blocks.append(_safe_logit(p_bg))
            names.extend([f"oof_bge_{lab}_{c}" for c in cls2])
        print(f"  OOF multiclass {lab:16s} ({len(cls)} cls) in {time.time()-t1:.1f}s")

    # 2. Binary signal OOF from full, client-only, subj+cs, staff-only, and bge
    t2 = time.time()
    for s in SIG_LIST:
        keep = (~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)).to_numpy()
        y = df[f"y_{s}"].astype(int).to_numpy()
        p_full = _fit_oof_linear_binary(X_full_wc, y, keep, tr_mask, fold_id, C=3.0)
        blocks.append(_safe_logit(p_full)[:, None])
        names.append(f"oof_full_sig_{s}")
        raw_lin[f"sig_{s}"] = p_full

        if s in CLIENT_STANCE_SIGS:
            p_cl = _fit_oof_linear_binary(X_client_wc, y, keep, tr_mask, fold_id, C=2.5)
            blocks.append(_safe_logit(p_cl)[:, None])
            names.append(f"oof_cl_sig_{s}")
            # Explicit speaker contrast: client logit minus full logit
            blocks.append((_safe_logit(p_cl) - _safe_logit(p_full))[:, None])
            names.append(f"oof_diff_cl_full_{s}")
        if s in CS_EVENT_SIGS:
            p_scs = _fit_oof_linear_binary(X_scs, y, keep, tr_mask, fold_id, C=2.5)
            blocks.append(_safe_logit(p_scs)[:, None])
            names.append(f"oof_scs_sig_{s}")
        if s == "staff_concern":
            p_st = _fit_oof_linear_binary(X_staff, y, keep, tr_mask, fold_id, C=2.0)
            blocks.append(_safe_logit(p_st)[:, None])
            names.append("oof_staff_sig_staff_concern")
        if X_bge is not None:
            p_bg = _fit_oof_linear_binary(X_bge, y, keep, tr_mask, fold_id, C=3.0)
            blocks.append(_safe_logit(p_bg)[:, None])
            names.append(f"oof_bge_sig_{s}")
    print(f"  OOF binary signals ({len(SIG_LIST)}) in {time.time()-t2:.1f}s")

    X_oof = np.hstack(blocks).astype(np.float32)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    save_dict = {"thread_id": tids, "X_oof": X_oof, "names": np.array(names)}
    for k, v in raw_lin.items():
        save_dict[f"lin_{k}"] = v
    np.savez_compressed(cache_path, **save_dict)
    print(f"cached multi-view OOF -> {cache_path} ({X_oof.shape}) in {time.time()-t0:.1f}s")
    return X_oof, names, raw_lin


def fit_5fold_lgbm_multiclass(
    X: np.ndarray,
    y_str: np.ndarray,
    keep: np.ndarray,
    tr_mask: np.ndarray,
    ca_mask: np.ndarray,
    te_mask: np.ndarray,
    fold_id: np.ndarray,
    n_splits: int = 5,
    params: dict | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str], np.ndarray, np.ndarray]:
    """5-fold client-grouped LightGBM inside TRAIN; returns (oof_tr_all, p_cal, p_test, classes, c_ok, t_ok)."""
    tr_keep = tr_mask & keep
    classes = sorted(np.unique(y_str[tr_keep]).tolist())
    c2i = {c: i for i, c in enumerate(classes)}
    K = len(classes)

    c_idx = np.where(ca_mask & keep)[0]
    t_idx = np.where(te_mask & keep)[0]
    c_ok = np.array([v in c2i for v in y_str[c_idx]])
    t_ok = np.array([v in c2i for v in y_str[t_idx]])

    oof_all = np.full((len(y_str), K), 1.0 / K, dtype=np.float32)
    p_cal_sum = np.zeros((c_ok.sum(), K), dtype=np.float64)
    p_te_sum = np.zeros((t_ok.sum(), K), dtype=np.float64)
    p_non_tr_sum = np.zeros(((~tr_mask).sum(), K), dtype=np.float64)

    base = dict(
        objective="multiclass",
        num_class=K,
        n_estimators=600,
        learning_rate=0.04,
        num_leaves=31,
        colsample_bytree=0.35,
        subsample=0.8,
        subsample_freq=1,
        min_child_samples=25,
        reg_alpha=0.5,
        reg_lambda=2.0,
        n_jobs=-1,
        verbose=-1,
    )
    if params:
        base.update(params)

    X_cal_eval = X[c_idx[c_ok]]
    X_te_eval = X[t_idx[t_ok]]
    X_non_tr = X[~tr_mask]

    for f in range(n_splits):
        fit_m = tr_keep & (fold_id != f)
        val_m = tr_keep & (fold_id == f)
        val_all_m = tr_mask & (fold_id == f)
        yf = np.array([c2i[v] for v in y_str[fit_m]], dtype=np.int32)
        yv = np.array([c2i[v] for v in y_str[val_m]], dtype=np.int32)
        clf = lgb.LGBMClassifier(**base, random_state=42 + f)
        clf.fit(
            X[fit_m], yf,
            eval_set=[(X[val_m], yv)],
            callbacks=[lgb.early_stopping(35, verbose=False)],
        )
        oof_all[val_all_m] = clf.predict_proba(X[val_all_m]).astype(np.float32)
        p_cal_sum += clf.predict_proba(X_cal_eval)
        p_te_sum += clf.predict_proba(X_te_eval)
        p_non_tr_sum += clf.predict_proba(X_non_tr)

    oof_all[~tr_mask] = (p_non_tr_sum / n_splits).astype(np.float32)
    return oof_all, (p_cal_sum / n_splits).astype(np.float32), (p_te_sum / n_splits).astype(np.float32), classes, c_ok, t_ok


def fit_5fold_lgbm_binary(
    X: np.ndarray,
    y: np.ndarray,
    keep: np.ndarray,
    tr_mask: np.ndarray,
    ca_mask: np.ndarray,
    te_mask: np.ndarray,
    fold_id: np.ndarray,
    n_splits: int = 5,
    params: dict | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """5-fold client-grouped LightGBM inside TRAIN; returns (oof_all, sc_cal_keep, sc_test_keep)."""
    tr_keep = tr_mask & keep
    oof_all = np.zeros(len(y), dtype=np.float32)
    p_non_tr_sum = np.zeros((~tr_mask).sum(), dtype=np.float64)

    pos_w = float((y[tr_keep] == 0).sum()) / max(1.0, float((y[tr_keep] == 1).sum()))
    base = dict(
        objective="binary",
        n_estimators=700,
        learning_rate=0.035,
        num_leaves=31,
        colsample_bytree=0.35,
        subsample=0.8,
        subsample_freq=1,
        min_child_samples=25,
        reg_alpha=0.5,
        reg_lambda=3.0,
        scale_pos_weight=min(pos_w, 20.0),
        n_jobs=-1,
        verbose=-1,
    )
    if params:
        base.update(params)

    X_non_tr = X[~tr_mask]
    for f in range(n_splits):
        fit_m = tr_keep & (fold_id != f)
        val_m = tr_keep & (fold_id == f)
        val_all_m = tr_mask & (fold_id == f)
        clf = lgb.LGBMClassifier(**base, random_state=42 + f)
        clf.fit(
            X[fit_m], y[fit_m],
            eval_set=[(X[val_m], y[val_m])],
            eval_metric="auc",
            callbacks=[lgb.early_stopping(40, verbose=False)],
        )
        oof_all[val_all_m] = clf.predict_proba(X[val_all_m])[:, 1].astype(np.float32)
        p_non_tr_sum += clf.predict_proba(X_non_tr)[:, 1]

    oof_all[~tr_mask] = (p_non_tr_sum / n_splits).astype(np.float32)
    return oof_all, oof_all[ca_mask & keep], oof_all[te_mask & keep]


def evaluate_and_report(
    round_num: int,
    df: pd.DataFrame,
    tr_mask: np.ndarray,
    ca_mask: np.ndarray,
    te_mask: np.ndarray,
    mc_preds: dict[str, tuple[np.ndarray, np.ndarray, list[str], np.ndarray, np.ndarray]],
    sig_preds: dict[str, np.ndarray],
    n_features: int,
    elapsed: float,
    out_dir: Path,
    extra_meta: dict | None = None,
) -> dict:
    """Compute leak-free test metrics (cutoffs strictly from cal) and print summary table."""
    te_hold = te_mask & df.temporal_holdout.to_numpy()
    metrics: dict = {
        "round": round_num,
        "built_utc": datetime.now(timezone.utc).isoformat(),
        "n_features": int(n_features),
        "splits": {
            "train": int(tr_mask.sum()), "cal": int(ca_mask.sum()),
            "test": int(te_mask.sum()), "test_holdout": int(te_hold.sum()),
        },
        "multiclass": {},
        "signals": {},
        "elapsed_seconds": round(elapsed, 1),
    }
    if extra_meta:
        metrics.update(extra_meta)

    print(f"\n=== ROUND {round_num} MULTI-CLASS (cal cutoffs -> test evaluation) ===")
    print(f"{'label':18}{'classes':>8}{'agree':>8}{'kept@90%':>10}{'acc':>7}{'kept@95%':>10}{'acc':>7}")
    for lab, mcol in MULTI.items():
        keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
        y_str = df[f"y_{lab}"].astype(str).to_numpy()
        pc, pt, classes, c_ok, t_ok = mc_preds[lab]
        c2i = {c: i for i, c in enumerate(classes)}
        yc = np.array([c2i[v] for v in y_str[ca_mask & keep][c_ok]], dtype=np.int32)
        yt = np.array([c2i[v] for v in y_str[te_mask & keep][t_ok]], dtype=np.int32)

        cc, cconf = (pc.argmax(1) == yc).astype(float), pc.max(1)
        tc, tconf = (pt.argmax(1) == yt).astype(float), pt.max(1)
        rec = {"classes": len(classes), "agree": round(float(tc.mean()), 4)}
        line = f"{lab:18}{len(classes):>8}{tc.mean():>8.1%}"
        for target in (0.90, 0.95):
            cut = cutoff_for(cc, cconf, target)
            k = tconf >= cut
            acc = float(tc[k].mean()) if k.any() else float("nan")
            rec[f"kept@{int(target*100)}"] = round(float(k.mean()), 4)
            rec[f"acc@{int(target*100)}"] = round(acc, 4) if not np.isnan(acc) else None
            line += f"{k.mean():>10.1%}{acc:>7.1%}"
        metrics["multiclass"][lab] = rec
        print(line)

    print(f"\n=== ROUND {round_num} SIGNALS (cal thresholds -> test evaluation) ===")
    print(f"{'signal':26}{'rate':>7}{'AUC':>7}{'clear@95':>10}{'rec@95':>8}{'clear@99':>10}{'rec@99':>8}")
    aucs = []
    for s in SIG_LIST:
        keep = (~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)).to_numpy()
        y = df[f"y_{s}"].astype(int).to_numpy()
        c, t = ca_mask & keep, te_mask & keep
        if s not in sig_preds or y[c].sum() < 2 or y[t].sum() < 2:
            continue
        sc_all = sig_preds[s]
        sc_c, sc_t = sc_all[c], sc_all[t]
        auc = float(roc_auc_score(y[t], sc_t))
        aucs.append(auc)
        rec = {"rate": round(float(y[keep].mean()), 4), "auc": round(auc, 4)}
        line = f"{s:26}{y[keep].mean():>7.1%}{auc:>7.3f}"
        for r_tgt in (0.95, 0.99):
            thr = float(np.quantile(sc_c[y[c] == 1], 1.0 - r_tgt))
            clr = float((sc_t < thr).mean())
            rec_a = float((sc_t[y[t] == 1] >= thr).mean())
            rec[f"clear@{int(r_tgt*100)}"] = round(clr, 4)
            rec[f"rec@{int(r_tgt*100)}"] = round(rec_a, 4)
            line += f"{clr:>10.1%}{rec_a:>8.1%}"
        metrics["signals"][s] = rec
        print(line)

    metrics["mean_signal_auc"] = round(float(np.mean(aucs)), 4) if aucs else None
    print(f"\nMean signal AUC across {len(aucs)} targets: {metrics['mean_signal_auc']:.4f}")

    # Temporal holdout check on any_client_friction + topic
    te_h_unmasked = te_hold & (~df.mask_signals).to_numpy()
    if te_h_unmasked.any() and "any_client_friction" in sig_preds:
        yh = df["y_any_client_friction"].astype(int).to_numpy()[te_h_unmasked]
        sh = sig_preds["any_client_friction"][te_h_unmasked]
        auc_h = float(roc_auc_score(yh, sh))
        metrics["temporal_holdout_any_friction_auc"] = round(auc_h, 4)
        print(f"Temporal holdout slice ({te_h_unmasked.sum():,} test threads): any_client_friction AUC = {auc_h:.4f}")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / f"tier1_lgbm_fullctx_r{round_num}_metrics.json"
    out_json.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"wrote {out_json} ({elapsed:.1f}s)")
    return metrics


def run_round(round_num: int, args) -> dict:
    t0 = time.time()
    df = pd.read_parquet(args.table)
    fit = df.split.isin(["train", "cal"]) & ~(args.no_holdout & df.temporal_holdout)
    tr = ((df.split == "train") & fit).to_numpy()
    ca = ((df.split == "cal") & fit).to_numpy()
    te = (df.split == "test").to_numpy()
    tids = df["thread_id"].to_numpy(dtype=np.int64)
    fold_id = get_train_client_folds(df, tr, n_splits=5)

    cache_dir = args.out_dir / "cache_fullctx"
    cache_dir.mkdir(parents=True, exist_ok=True)
    print(f"=== Starting Model 2 Round {round_num} (train={tr.sum():,}, cal={ca.sum():,}, test={te.sum():,}) ===")

    # Step A: Full-context speaker parsing + domain features + tabular f_* + cached bge PCA + full-context LSA
    t1 = time.time()
    views, X_dom, dom_names = parse_all_threads(df["text"].tolist())
    print(f"parsed 100% full-context speaker views + {X_dom.shape[1]} domain/structural features in {time.time()-t1:.1f}s")

    X_tab, tab_names = build_tabular_features(df, tr)
    X_lsa, lsa_names = build_lsa_features(views, tr, cache_dir / "lsa_fullctx_v1.npz", tids)

    bge_pair = load_cached_bge(df, args.out_dir)
    blocks = [X_tab, X_dom, X_lsa]
    if bge_pair is not None:
        for mat in bge_pair:
            pca = PCA(n_components=64, random_state=42)
            pca.fit(mat[tr])
            blocks.append(pca.transform(mat).astype(np.float32))
        cos_fc = (bge_pair[0] * bge_pair[1]).sum(axis=1, keepdims=True).astype(np.float32)
        blocks.append(cos_fc)
        print("attached cached bge-small PCA (64x2 + cos)")

    X_r1 = np.hstack(blocks).astype(np.float32)
    print(f"Round 1 base feature matrix: {X_r1.shape[0]:,} x {X_r1.shape[1]}")

    if round_num == 1:
        mc_preds = {}
        for lab, mcol in MULTI.items():
            keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
            y_str = df[f"y_{lab}"].astype(str).to_numpy()
            _, pc, pt, cls, c_ok, t_ok = fit_5fold_lgbm_multiclass(X_r1, y_str, keep, tr, ca, te, fold_id)
            mc_preds[lab] = (pc, pt, cls, c_ok, t_ok)

        sig_preds = {}
        for s in SIG_LIST:
            keep = (~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)).to_numpy()
            y = df[f"y_{s}"].astype(int).to_numpy()
            oof_all, _, _ = fit_5fold_lgbm_binary(X_r1, y, keep, tr, ca, te, fold_id)
            sig_preds[s] = oof_all

        return evaluate_and_report(1, df, tr, ca, te, mc_preds, sig_preds, X_r1.shape[1], time.time() - t0, args.out_dir)

    # Step B (Round 2 & 3): Speaker-aware full-context multi-view OOF linear probabilities
    X_oof, oof_names, raw_lin = build_multiview_oof_features(
        df, views, bge_pair, tr, fold_id, cache_dir / "multiview_oof_v1.npz"
    )
    X_r2 = np.hstack([X_oof, X_tab, X_dom, X_lsa] + blocks[3:]).astype(np.float32)
    print(f"Round 2 combined feature matrix: {X_r2.shape[0]:,} x {X_r2.shape[1]} (incl. {X_oof.shape[1]} OOF logits)")

    r2_cache = cache_dir / "r2_stage1_oof_v1.npz"
    if round_num == 2 or not r2_cache.exists():
        mc_preds_r2 = {}
        mc_oof_r2: dict[str, np.ndarray] = {}
        mc_cls_r2: dict[str, list[str]] = {}
        for lab, mcol in MULTI.items():
            tl = time.time()
            keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
            y_str = df[f"y_{lab}"].astype(str).to_numpy()
            extra_p = {"colsample_bytree": 0.25, "reg_lambda": 4.0, "min_child_samples": 30}
            if lab == "subtopic":
                extra_p["max_bin"] = 127
            oof_mc, pc, pt, cls, c_ok, t_ok = fit_5fold_lgbm_multiclass(
                X_r2, y_str, keep, tr, ca, te, fold_id, params=extra_p,
            )
            mc_preds_r2[lab] = (pc, pt, cls, c_ok, t_ok)
            mc_oof_r2[lab] = oof_mc
            mc_cls_r2[lab] = cls
            print(f"  [R2] multiclass {lab:16s} done ({time.time()-tl:.1f}s)")

        sig_oof_r2: dict[str, np.ndarray] = {}
        ts_all = time.time()
        for s in SIG_LIST:
            keep = (~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)).to_numpy()
            y = df[f"y_{s}"].astype(int).to_numpy()
            oof_all, _, _ = fit_5fold_lgbm_binary(
                X_r2, y, keep, tr, ca, te, fold_id,
                params={"colsample_bytree": 0.25, "reg_lambda": 5.0, "min_child_samples": 30},
            )
            sig_oof_r2[s] = oof_all
        print(f"  [R2] all {len(SIG_LIST)} binary signals done ({time.time()-ts_all:.1f}s)")

        save_r2 = {"thread_id": tids}
        for lab, arr in mc_oof_r2.items():
            save_r2[f"mc_{lab}"] = arr
            save_r2[f"cls_{lab}"] = np.array(mc_cls_r2[lab])
        for s, arr in sig_oof_r2.items():
            save_r2[f"sig_{s}"] = arr
        np.savez_compressed(r2_cache, **save_r2)
        print(f"cached Stage-1 LightGBM OOF -> {r2_cache}")

        if round_num == 2:
            return evaluate_and_report(2, df, tr, ca, te, mc_preds_r2, sig_oof_r2, X_r2.shape[1], time.time() - t0, args.out_dir)
    else:
        z2 = np.load(r2_cache, allow_pickle=False)
        mc_oof_r2 = {lab: z2[f"mc_{lab}"].astype(np.float32) for lab in MULTI}
        mc_cls_r2 = {lab: list(z2[f"cls_{lab}"]) for lab in MULTI}
        sig_oof_r2 = {s: z2[f"sig_{s}"].astype(np.float32) for s in SIG_LIST}
        print(f"loaded cached Stage-1 LightGBM OOF from {r2_cache}")

    # Step C (Round 3): Cross-target meta-stacking, topic-conditioned subtopic, prevalence-adaptive regularization,
    # calibrated composite friction router, and cal-selected LGBM+Linear probability blend!
    print("building Stage-2 cross-target meta features ...")
    s1_blocks = []
    for lab in ("topic", "nature", "client_sentiment"):
        s1_blocks.append(_safe_logit(mc_oof_r2[lab]))
    for s in SIG_LIST:
        s1_blocks.append(_safe_logit(sig_oof_r2[s])[:, None])

    # Analytical friction aggregations across all observed individual friction signals (strictly OOF!)
    obs_fric = [s for s in FRICTION_SIGNALS if s in sig_oof_r2]
    F_mat = np.column_stack([sig_oof_r2[s] for s in obs_fric]).astype(np.float64)
    F_lin = np.column_stack([raw_lin[f"sig_{s}"] for s in obs_fric if f"sig_{s}" in raw_lin]).astype(np.float64)

    fric_max = F_mat.max(axis=1, keepdims=True)
    fric_top2 = np.sort(F_mat, axis=1)[:, -2:-1]
    fric_union = 1.0 - np.prod(1.0 - np.clip(F_mat, 0.0, 0.9999), axis=1, keepdims=True)
    fric_sum = F_mat.sum(axis=1, keepdims=True)
    fric_lin_max = F_lin.max(axis=1, keepdims=True)
    fric_lin_union = 1.0 - np.prod(1.0 - np.clip(F_lin, 0.0, 0.9999), axis=1, keepdims=True)
    agg_fric = np.hstack([
        _safe_logit(fric_max), _safe_logit(fric_top2), _safe_logit(fric_union),
        fric_sum.astype(np.float32), _safe_logit(fric_lin_max), _safe_logit(fric_lin_union),
    ]).astype(np.float32)

    X_s2_meta = np.hstack(s1_blocks + [agg_fric]).astype(np.float32)
    X_r3 = np.hstack([X_s2_meta, X_oof, X_tab, X_dom]).astype(np.float32)
    print(f"Round 3 Stage-2 feature matrix: {X_r3.shape[0]:,} x {X_r3.shape[1]} (compact cross-target + OOF + tab + dom)")

    # Helper: blend probability predictions on cal (selecting alpha in [0, 1] by log_loss / AUC on cal)
    blend_weights: dict[str, float] = {}
    mc_preds_r3 = {}
    mc_oof_r3: dict[str, np.ndarray] = {}

    for lab, mcol in MULTI.items():
        tl = time.time()
        keep = (df[f"y_{lab}"].notna() & (~df[mcol] if mcol else True)).to_numpy()
        y_str = df[f"y_{lab}"].astype(str).to_numpy()
        p_mc = {"learning_rate": 0.03, "num_leaves": 23, "colsample_bytree": 0.3,
                "reg_alpha": 1.0, "reg_lambda": 6.0, "min_child_samples": 30}
        if lab == "subtopic":
            p_mc["max_bin"] = 127
        oof_s2, pc_s2, pt_s2, cls, c_ok, t_ok = fit_5fold_lgbm_multiclass(
            X_r3, y_str, keep, tr, ca, te, fold_id, params=p_mc,
        )
        # Select blend weights (w_s2, w_s1, w_lin) strictly on TRAIN OOF (keeps CAL 100% untouched for cutoffs!)
        c2i = {c: i for i, c in enumerate(cls)}
        tr_idx = np.where(tr & keep)[0]
        c_idx = np.where(ca & keep)[0][c_ok]
        t_idx = np.where(te & keep)[0][t_ok]
        ytr = np.array([c2i[v] for v in y_str[tr_idx]], dtype=np.int32)

        p2_tr, p1_tr, pl_tr = oof_s2[tr_idx], mc_oof_r2[lab][tr_idx], raw_lin[f"mc_{lab}"][tr_idx]
        pc_s1, pt_s1 = mc_oof_r2[lab][c_idx], mc_oof_r2[lab][t_idx]
        pc_lin, pt_lin = raw_lin[f"mc_{lab}"][c_idx], raw_lin[f"mc_{lab}"][t_idx]

        best_ll = float("inf")
        best_w = (0.5, 0.25, 0.25)
        for w2 in (0.0, 0.2, 0.35, 0.5, 0.65, 0.8, 1.0):
            for w1 in (0.0, 0.15, 0.3, 0.5):
                wl = round(1.0 - w2 - w1, 4)
                if wl < -1e-6:
                    continue
                wl = max(0.0, wl)
                pb = w2 * p2_tr + w1 * p1_tr + wl * pl_tr
                pb = np.clip(pb, 1e-6, 1.0)
                pb /= pb.sum(axis=1, keepdims=True)
                ll = float(log_loss(ytr, pb, labels=list(range(len(cls)))))
                if ll < best_ll:
                    best_ll = ll
                    best_w = (w2, w1, wl)

        w2, w1, wl = best_w
        oof_full_blend = w2 * oof_s2 + w1 * mc_oof_r2[lab] + wl * raw_lin[f"mc_{lab}"]
        oof_full_blend /= np.maximum(oof_full_blend.sum(axis=1, keepdims=True), 1e-8)
        pc_final = w2 * pc_s2 + w1 * pc_s1 + wl * pc_lin
        pt_final = w2 * pt_s2 + w1 * pt_s1 + wl * pt_lin
        pc_final /= np.maximum(pc_final.sum(axis=1, keepdims=True), 1e-8)
        pt_final /= np.maximum(pt_final.sum(axis=1, keepdims=True), 1e-8)

        # Topic-conditioned subtopic boost: choose gamma strictly on TRAIN OOF
        if lab == "subtopic" and "topic" in mc_oof_r3:
            sub_to_topics: dict[str, list[str]] = {}
            for tname, sdict in SUBTOPICS.items():
                for sname in sdict:
                    sub_to_topics.setdefault(sname, []).append(tname)
                sub_to_topics.setdefault("other", []).append(tname)

            t_cls = mc_cls_r2["topic"]
            t_c2i = {c: i for i, c in enumerate(t_cls)}
            ptop_tr = mc_oof_r3["topic"][tr_idx]
            ptop_c = mc_oof_r3["topic"][c_idx]
            ptop_t = mc_oof_r3["topic"][t_idx]

            def _apply_topic_prior(p_sub: np.ndarray, p_top: np.ndarray, gamma: float) -> np.ndarray:
                if gamma <= 0:
                    return p_sub
                prior = np.ones_like(p_sub)
                for j, sname in enumerate(cls):
                    if sname == "other":
                        continue
                    t_ids = [t_c2i[t] for t in sub_to_topics.get(sname, []) if t in t_c2i]
                    if t_ids:
                        prior[:, j] = np.clip(p_top[:, t_ids].sum(axis=1), 1e-4, 1.0) ** gamma
                out = p_sub * prior
                out /= np.maximum(out.sum(axis=1, keepdims=True), 1e-8)
                return out

            p_sub_tr = oof_full_blend[tr_idx]
            best_g, best_gll = 0.0, float(log_loss(ytr, p_sub_tr, labels=list(range(len(cls)))))
            for g in (0.0, 0.15, 0.3, 0.5, 0.75):
                pg = _apply_topic_prior(p_sub_tr, ptop_tr, g)
                ll = float(log_loss(ytr, pg, labels=list(range(len(cls)))))
                if ll < best_gll:
                    best_gll = ll
                    best_g = g
            pc_final = _apply_topic_prior(pc_final, ptop_c, best_g)
            pt_final = _apply_topic_prior(pt_final, ptop_t, best_g)
            blend_weights["subtopic_topic_gamma"] = best_g

        mc_oof_r3[lab] = oof_full_blend.astype(np.float32)
        mc_preds_r3[lab] = (pc_final.astype(np.float32), pt_final.astype(np.float32), cls, c_ok, t_ok)
        blend_weights[f"mc_{lab}"] = list(best_w)  # type: ignore[assignment]
        print(f"  [R3] multiclass {lab:16s} w={best_w} ({time.time()-tl:.1f}s)")

    # Binary signals: prevalence-adaptive Stage-2 LightGBM + calibrated L2 linear meta + TRAIN-OOF-chosen blend
    sig_preds_r3: dict[str, np.ndarray] = {}
    ts3 = time.time()
    for s in SIG_LIST:
        keep = (~df.mask_signals & (~df[SIGNAL_MASK[s]] if s in SIGNAL_MASK else True)).to_numpy()
        y = df[f"y_{s}"].astype(int).to_numpy()
        is_rare = s in RARE_SIGNALS
        lgb_params = (
            {"learning_rate": 0.025, "num_leaves": 15, "max_depth": 5, "colsample_bytree": 0.4,
             "min_child_samples": 40, "reg_alpha": 1.5, "reg_lambda": 12.0}
            if is_rare else
            {"learning_rate": 0.03, "num_leaves": 23, "colsample_bytree": 0.3,
             "min_child_samples": 30, "reg_alpha": 1.0, "reg_lambda": 6.0}
        )
        oof_s2, _, _ = fit_5fold_lgbm_binary(X_r3, y, keep, tr, ca, te, fold_id, params=lgb_params)

        # Calibrated Logistic meta-stacker on Stage-1 cross-target logits + analytical friction aggs (train-fitted)
        p_meta = _fit_oof_linear_binary(X_s2_meta, y, keep, tr, fold_id, C=0.5 if is_rare else 1.5)
        p_lin = raw_lin[f"sig_{s}"]
        p_s1 = sig_oof_r2[s]

        # Standardize each model's logits on TRAIN so scales match, then pick blend strictly on TRAIN OOF AUC!
        tk = tr & keep
        yt = y[tk]

        def _zstd(p: np.ndarray) -> np.ndarray:
            z = _safe_logit(p)
            mu = float(z[tk].mean())
            sd = float(z[tk].std()) + 1e-6
            return ((z - mu) / sd).astype(np.float32)

        z_s2, z_s1, z_lin, z_meta = _zstd(oof_s2), _zstd(p_s1), _zstd(p_lin), _zstd(p_meta)

        best_auc = -1.0
        best_w = (0.35, 0.25, 0.25, 0.15)
        candidates = [
            (1.0, 0.0, 0.0, 0.0),
            (0.0, 1.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
            (0.50, 0.50, 0.00, 0.00),
            (0.45, 0.25, 0.30, 0.00),
            (0.35, 0.25, 0.25, 0.15),
            (0.30, 0.20, 0.35, 0.15),
            (0.25, 0.20, 0.40, 0.15),
            (0.50, 0.20, 0.15, 0.15),
            (0.35, 0.15, 0.25, 0.25),
            (0.20, 0.20, 0.30, 0.30),
            (0.60, 0.20, 0.10, 0.10),
        ]
        for w2, w1, wl, wm in candidates:
            sc_tr = w2 * z_s2[tk] + w1 * z_s1[tk] + wl * z_lin[tk] + wm * z_meta[tk]
            auc_tr = float(roc_auc_score(yt, sc_tr))
            if auc_tr > best_auc:
                best_auc = auc_tr
                best_w = (w2, w1, wl, wm)

        w2, w1, wl, wm = best_w
        sig_preds_r3[s] = expit(w2 * z_s2 + w1 * z_s1 + wl * z_lin + wm * z_meta).astype(np.float32)
        blend_weights[f"sig_{s}"] = list(best_w)  # type: ignore[assignment]
    print(f"  [R3] all {len(SIG_LIST)} binary signals done ({time.time()-ts3:.1f}s)")

    return evaluate_and_report(
        3, df, tr, ca, te, mc_preds_r3, sig_preds_r3, X_r3.shape[1], time.time() - t0, args.out_dir,
        extra_meta={"blend_weights": blend_weights},
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Tier 1 full-context LightGBM pipeline (Rounds 1-3)")
    ap.add_argument("--table", type=Path, default=WORK / "datasets" / "train_v1.parquet")
    ap.add_argument("--round", type=int, choices=[1, 2, 3], required=True)
    ap.add_argument("--no-holdout", action="store_true", help="Drop temporal_holdout threads from train/cal")
    ap.add_argument("--out-dir", type=Path, default=WORK / "models")
    args = ap.parse_args()
    run_round(args.round, args)


if __name__ == "__main__":
    main()
