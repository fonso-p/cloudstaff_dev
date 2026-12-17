"""Training table for the Tier 1 / Tier 2 models: work/datasets/train_v1.parquet (+ train_v1.manifest.json).

One row per labelled thread (labels_v1.parquet), with:
  text            full thread text rebuilt from pipeline message_signals (never from the stale batches/ digests):
                  every message in full, reply-link order then UTC time (msg_order.py, signals.message_utc),
                  pasted Cloudstaff blocks marked (pasted.py), the outside-thread follow-up note, and the
                  point-in-time CRM header (schema_v3.crm_header from full_run/client_context.parquet) on top.
  f_*             tabular features: messages by party, last sender party, client words, reply stats (p50 / max /
                  plausible pairs), unanswered + follow-up type, apologies by type, complaint keywords, staff
                  linked by staff_mentions.py, client_context (headcount, deltas, tenure, status).
  y_*             v3 labels (schema_v3.from_v2) + any_client_friction + deterministic staff_involved.
  mask_*          True = leave this label OUT of the loss / eval for this row:
                    mask_signals                      digest hid messages and not yet full-text relabelled
                    mask_notice_period_dispute        brief before b339 never asked for it (or mask_signals)
                    mask_competitor_or_insourcing     b000-b049: pre-tightening prospect / partner FPs (or mask_signals)
                    mask_nature                       b000-b119: scrubbed input shifted nature (p=0.0005)
                    mask_staff_involved_llm           b000-b119: scrubbing hid names (use y_staff_involved_det)
                    mask_v3_new_fields                churn_threat, complaint_target, complaint_severity: v2 never
                                                      asked (False on rows labelled natively on brief v3)
                    mask_subtopic_new                 v2 subtopic "other" may be one of the 7 new v3 subtopics
  is_fulltext_label   input_mode == fulltext (labeller read every message in full: group1 relabels, short_two_way)
  is_v3_label         schema_version == v3.0 (brief v3 on full text: group1 from g091, short_two_way)
  split           train / cal / test, 70 / 15 / 15, grouped by client (stable md5 hash of the client name)
  temporal_holdout  the thread's last message is in the final 2 months of the export (>= HOLDOUT_FROM)

    python build_training_table.py [--work <work dir>] [--name train_v1] [--force]

Client data: the output stays in OneDrive work/datasets; never commit it. Text keeps names and addresses: it
is for the in-house GPU only (Tier 1 / Tier 2), never for an external API.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from full_run import RUN  # noqa: E402
from schema_v3 import SCHEMA_VERSION, SIGNALS, crm_header, from_v2  # noqa: E402

WORK = RUN.parent
HOLDOUT_FROM = pd.Timestamp("2026-09-15")      # export 2026-11-15 minus 2 months
SPLITS = (("train", 70), ("cal", 85), ("test", 100))   # cumulative percent of the client hash
APOLOGY_TYPES = ["delay", "error", "inconvenience", "empathy", "politeness", "other"]
CLIENT_PARTIES = ("client", "client?")


def split_of(client) -> str:
    h = int(hashlib.md5(str(client).strip().lower().encode()).hexdigest(), 16) % 100
    return next(s for s, cut in SPLITS if h < cut)


def texts(lab: pd.DataFrame, notes: dict) -> dict[int, str]:
    """th -> full thread text (fulltext.build_texts, header from labels, not from batches/)."""
    from fulltext import build_texts
    hd = {}
    for r in lab.itertuples():
        d = {"client": r.client, "subjects": r.subjects}
        if r.thread_id in notes:
            d["note"] = notes[r.thread_id]
        hd[int(r.thread_id)] = ("", d)
    built = build_texts(list(hd), hd)
    return {th: t for th, (t, _) in built.items()}


def message_features(ths: set) -> pd.DataFrame:
    ms = pd.read_parquet(WORK / "pipeline" / "signals" / "message_signals.parquet",
                         columns=["thread_id", "mkey", "sent", "sent_utc", "party", "apology", "complaint_hit", "pos"])
    ms = ms[ms.thread_id.isin(ths)].drop_duplicates(["thread_id", "mkey"]).copy()
    ms["t"] = pd.to_datetime(ms.sent_utc, utc=True).dt.tz_localize(None).fillna(pd.to_datetime(ms.sent))
    ms = ms.sort_values(["thread_id", "t", "pos"], ascending=[True, True, False])
    g = ms.groupby("thread_id")
    f = pd.DataFrame({
        "f_n_unique_msgs": g.size(),
        "f_last_party": g.party.last(),
        "f_first_party": g.party.first(),
        "f_client_last": g.party.last().isin(CLIENT_PARTIES),
        "f_complaint_kw": g.complaint_hit.count(),
    })
    ap = pd.crosstab(ms.thread_id, ms.apology).reindex(columns=APOLOGY_TYPES, fill_value=0)
    ap.columns = [f"f_apology_{c}" for c in ap.columns]
    return f.join(ap).fillna({c: 0 for c in ap.columns})


def build(args) -> None:
    W = Path(args.work)
    out = W / "datasets" / f"{args.name}.parquet"
    if out.exists() and not args.force:
        sys.exit(f"{out} exists (use --force)")
    lab = pd.read_parquet(W / "datasets" / "labels_v1.parquet")
    ths = set(lab.thread_id)
    cat = pd.read_parquet(W / "pipeline" / "catalog" / "thread_catalog.parquet")
    cat = cat[cat.thread_id.isin(ths)].set_index("thread_id")
    un = pd.read_parquet(W / "pipeline" / "catalog" / "unanswered.parquet").set_index("thread_id")
    cc_path = W / "full_run" / "client_context.parquet"
    cc = pd.read_parquet(cc_path).set_index("thread_id") if cc_path.exists() else None
    non_causal_vals = {"prospect_at_time", "boomerang_inactive", "never_staffed"}
    if cc is None or bool(set(cc["client_status_pit"].dropna().unique()) & non_causal_vals):
        print("client_context.parquet missing or non-causal; computing strictly causal client_context on the fly ...", flush=True)
        from client_context import ClientContext
        cc = ClientContext().at(lab.client, lab["first"], causal=True)
        cc.index = lab.thread_id.values
        cc.index.name = "thread_id"
    keys = pd.read_parquet(W / "pipeline" / "threads" / "thread_keys.parquet").set_index("thread_id")
    rs = pd.read_parquet(W / "pipeline" / "signals" / "responses.parquet")
    rs = rs[rs.thread_id.isin(ths) & rs.plausible]
    st = pd.read_parquet(W / "pipeline" / "staff_mentions" / "thread_staff.parquet")
    st = st[st.thread_id.isin(ths) & ~st.in_list_only]

    # ---- labels (v3) and masks
    v3 = pd.DataFrame([from_v2(r) for r in lab.to_dict("records")], index=lab.thread_id)
    t = pd.DataFrame(index=lab.thread_id)
    t["thread_key"] = keys.thread_key.reindex(t.index)
    t["client"] = lab.client.values
    t["first"], t["last"] = lab["first"].values, lab["last"].values
    for c in ["label_source", "batch", "batch_num", "brief_version", "input_mode", "run_group", "weight"]:
        t[c] = lab[c].values
    for c in ["topic", "subtopic", "topic_2", "nature", "client_sentiment", "praise_target", "reduce_reason"]:
        t[f"y_{c}"] = v3[c].values
    t["y_signals"] = v3.signals.values
    for s in SIGNALS:
        t[f"y_{s}"] = v3.signals.map(lambda x, s=s: s in x).values
    t["y_any_client_friction"] = v3.any_client_friction.values
    t["y_staff_involved_llm"] = lab.staff_involved.map(lambda x: x is not None and len(x) > 0).values
    t["y_staff_involved_det"] = t.index.isin(st.thread_id)
    t["y_churn_risk_v2"] = lab.churn_risk.values

    bn = lab.batch_num.astype("Int64").fillna(-1).to_numpy()
    full = lab.input_mode.eq("fulltext").to_numpy()
    t["is_fulltext_label"] = full
    t["is_v3_label"] = ~v3.mask_churn_threat.to_numpy()
    t["mask_signals"] = (lab.digest_hid_messages.fillna(False).to_numpy() & ~full)
    t["mask_notice_period_dispute"] = v3.mask_notice_period_dispute.to_numpy() | t.mask_signals.to_numpy()
    t["mask_competitor_or_insourcing"] = ((bn < 50) & ~full) | t.mask_signals.to_numpy()
    t["mask_nature"] = (bn < 120) & ~full
    t["mask_staff_involved_llm"] = (bn < 120) & ~full
    # churn_threat / complaint_target / complaint_severity: v2 never asked them; native v3 rows carry them
    t["mask_v3_new_fields"] = v3.mask_churn_threat.to_numpy()
    t["mask_subtopic_new"] = ((v3.subtopic == "other") & v3.mask_churn_threat).to_numpy()
    # the columns exist on every row (null where masked) so Tier 1 / Tier 2 heads have a fixed layout
    t["y_churn_threat"] = [None if m else bool(y) for m, y in zip(t.mask_v3_new_fields, t.y_churn_threat)]
    for c in ["complaint_target", "complaint_severity"]:
        t[f"y_{c}"] = v3[c].where(~v3.mask_churn_threat, None).values

    # ---- tabular features
    F = {"messages": "f_messages", "client_msgs": "f_client_msgs", "cs_msgs": "f_cs_msgs", "staff_msgs": "f_staff_msgs",
         "other_external_msgs": "f_other_external_msgs", "unknown_msgs": "f_unknown_msgs",
         "embedded_staff_msgs": "f_embedded_staff_msgs", "words_client": "f_words_client", "apologies": "f_apologies",
         "complaint_kw_msgs": "f_complaint_kw_msgs", "template_share": "f_template_share", "two_way": "f_two_way",
         "logged_rows": "f_logged_rows"}
    for c, n in F.items():
        t[n] = cat[c].reindex(t.index).values
    t["f_duration_days"] = (pd.to_datetime(t["last"]) - pd.to_datetime(t["first"])).dt.total_seconds() / 86400
    g = rs.groupby("thread_id").hours
    t["f_reply_pairs"] = g.size().reindex(t.index).fillna(0).astype(int).values
    t["f_reply_p50_hours"] = g.median().reindex(t.index).values
    t["f_reply_max_hours"] = g.max().reindex(t.index).values
    t["f_reply_within_4h_share"] = g.apply(lambda h: (h <= 4).mean()).reindex(t.index).values
    t["f_unanswered_client"] = t.index.isin(un.index)
    t["f_followup"] = un.followup.reindex(t.index).fillna("answered_in_thread").where(t.f_unanswered_client, "answered_in_thread").values
    t["f_staff_linked"] = st.groupby("thread_id").csid.nunique().reindex(t.index).fillna(0).astype(int).values
    t["f_staff_linked_mentioned"] = st[st.mentioned > 0].groupby("thread_id").csid.nunique().reindex(t.index).fillna(0).astype(int).values
    mf = message_features(ths)
    for c in mf.columns:
        t[c] = mf[c].reindex(t.index).values
    # Strictly causal CRM features only (omit lookahead `days_to_first_start` and calendar artifact `capped_at_export`)
    for c in ["active_headcount", "headcount_delta_90d", "headcount_delta_180d", "tenure_months",
              "months_since_last_end", "spells", "client_status_pit"]:
        t[f"f_{c}"] = cc[c].reindex(t.index).values

    # ---- split
    t["split"] = t.client.map(split_of)
    t["temporal_holdout"] = pd.to_datetime(t["last"]) >= HOLDOUT_FROM

    # ---- text: CRM header + full thread
    notes = un.note.dropna().to_dict()
    print("building full texts ...", flush=True)
    tx = texts(lab, notes)
    hdr = {th: crm_header(r.client_status_pit, r.active_headcount, r.tenure_months, r.headcount_delta_90d)
           for th, r in cc.reindex(t.index).iterrows()}
    t["crm_header"] = [hdr[th] for th in t.index]
    t["text"] = [f"{hdr[th]}\n{tx.get(th, '')}" for th in t.index]
    t["text_chars"] = t.text.str.len()
    t = t.reset_index()

    out.parent.mkdir(parents=True, exist_ok=True)
    t.to_parquet(out)
    man = {"name": args.name, "built": datetime.now().isoformat(timespec="seconds"), "schema": SCHEMA_VERSION,
           "rows": len(t), "labels": "labels_v1.parquet", "holdout_from": str(HOLDOUT_FROM.date()),
           "split_threads": t.split.value_counts().to_dict(),
           "split_clients": t.groupby("split").client.nunique().to_dict(),
           "temporal_holdout": int(t.temporal_holdout.sum()),
           "masked": {c: int(t[c].sum()) for c in t.columns if c.startswith("mask_")},
           "v3_labels": int(t.is_v3_label.sum()), "fulltext_labels": int(t.is_fulltext_label.sum()),
           "positives_by_split": {s: {k: int(v) for k, v in t[t.split == s][[f"y_{x}" for x in SIGNALS] + ["y_any_client_friction"]].sum().items()}
                                  for s in ("train", "cal", "test")},
           "text_chars": {q: int(t.text_chars.quantile(p)) for q, p in [("p50", .5), ("p90", .9), ("p99", .99), ("max", 1)]}}
    (out.parent / f"{args.name}.manifest.json").write_text(json.dumps(man, indent=2, default=str), encoding="utf-8")
    print(json.dumps(man, indent=2, default=str))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=str(WORK))
    ap.add_argument("--name", default="train_v1")
    ap.add_argument("--force", action="store_true")
    build(ap.parse_args())


if __name__ == "__main__":
    main()
