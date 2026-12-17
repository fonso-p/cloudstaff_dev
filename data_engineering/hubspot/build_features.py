"""Multi-BU feature store and daily operational alerts queue built from HubSpot email labels & pipeline outputs.

Produces three downstream tables (default: `work/features/`):
  1. client_month_features.parquet   (grain: client x month)
       - Continuous monthly spine per active/observed client (includes silent months!)
       - Point-in-time CRM context at month-end via ClientContext (headcount, status, tenure, deltas, spells)
       - Monthly engagements started & disengagements (strictly within month)
       - Message-timestamped email volume, unique contacts, new client senders (champion turnover),
         apologies, complaint keywords, reply-time p50/p90 & SLA rates, unanswered threads
       - Strictly causal trailing-90d (prior 3 full months) volume ratios & silence ratios
       - Message-timestamped v3 signal counts/rates (using signal_messages.parquet where available,
         falling back to thread `last` timestamp so no signal leaks backward into earlier months)
       - Labelled-thread sentiment shares, 14 BU topic counts, key operational subtopics
         (new_contact, role_on_hold_or_cancelled, overdue_or_suspension, invoice_query_or_dispute,
         staff_buyout, client_ends_staff), churn_risk_v3 counts, and staff_mentions breadth
  2. staff_month_features.parquet    (grain: csid x client x month)
       - Per-staff linked mention counts (sender / recipient / named), threads involved,
         praise_target, complaint_target (plus v2 staff-issue complaint proxy),
         staff_performance_issue, staff_attendance_issue, staff_concern, reduce/replacement flags,
         sentiment counts, and engagement/disengagement flags
  3. alerts_queue.parquet            (deduplicated on thread_key x mkey x signal)
       - Daily operational alerts for:
           * complaint_severity == "severe_escalation"
           * churn_threat
           * competitor_or_insourcing
           * escalation_to_management
           * notice_period_dispute
           * overdue_unanswered (existing-client threads with followup == "none" and substantive message)

Works seamlessly on today's frozen v2 labels (`work/datasets/labels_v1.parquet`, mapped via
`schema_v3.from_v2`) and on future native v3 Tier 1 / Tier 2 outputs.

    python build_features.py [--work <work dir>] [--labels <parquet>] [--out-dir <dir>]
                             [--min-month YYYY-MM] [--max-month YYYY-MM] [--overdue-days 2]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client_context import ClientContext  # noqa: E402
from full_run import RUN  # noqa: E402
from schema_v3 import (  # noqa: E402
    FRICTION_SIGNALS,
    SCHEMA_VERSION,
    SIGNALS,
    TOPICS,
    any_client_friction,
    churn_risk_v3,
    from_v2,
)

WORK = RUN.parent
CLIENT_PARTIES = ("client", "client?")
KEY_SUBTOPICS = [
    "new_contact",
    "role_on_hold_or_cancelled",
    "overdue_or_suspension",
    "invoice_query_or_dispute",
    "staff_buyout",
    "client_ends_staff",
]
ALERT_SIGNALS_CRITICAL = ("churn_threat", "competitor_or_insourcing", "escalation_to_management")
ALERT_SIGNALS_HIGH = ("notice_period_dispute",)
OVERDUE_MIN_WORDS = 10


def _to_month_start(s: pd.Series) -> pd.Series:
    ts = pd.to_datetime(s, errors="coerce")
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("UTC").dt.tz_localize(None)
    return ts.dt.to_period("M").dt.to_timestamp()


def _to_naive_utc(s: pd.Series) -> pd.Series:
    ts = pd.to_datetime(s, errors="coerce")
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("UTC").dt.tz_localize(None)
    return ts


def load_v3_labels(labels_path: Path, thread_keys_path: Path) -> pd.DataFrame:
    """Load labels_v1 (v2) or native v3 labels and normalize into a uniform v3 DataFrame."""
    raw = pd.read_parquet(labels_path)
    tk = pd.read_parquet(thread_keys_path, columns=["thread_id", "thread_key"])
    is_v2 = "llm_topic" in raw.columns

    if is_v2:
        mapped = pd.DataFrame([from_v2(r) for r in raw.to_dict("records")])
        df = pd.DataFrame({
            "thread_id": raw["thread_id"].astype("int64").values,
            "client": raw["client"].astype("string").str.upper().values,
            "owner": raw["owner"].astype("string").values if "owner" in raw.columns else None,
            "first": _to_naive_utc(raw["first"]).values,
            "last": _to_naive_utc(raw["last"]).values,
            "topic": mapped["topic"].values,
            "subtopic": mapped["subtopic"].values,
            "topic_2": mapped["topic_2"].values,
            "nature": mapped["nature"].values,
            "client_sentiment": mapped["client_sentiment"].values,
            "signals": mapped["signals"].values,
            "any_client_friction": mapped["any_client_friction"].astype(bool).values,
            "complaint_target": mapped["complaint_target"].values,      # null on v2 rows, set on native v3 rows
            "complaint_severity": mapped["complaint_severity"].values,
            "praise_target": mapped["praise_target"].values,
            "reduce_reason": mapped["reduce_reason"].values,
            "client_status_pit": raw["client_status"].values if "client_status" in raw.columns else None,
            "summary": raw["summary"].astype("string").values if "summary" in raw.columns else None,
            "evidence": raw["evidence"].values if "evidence" in raw.columns else [None] * len(raw),
            "batch_num": raw["batch_num"].values if "batch_num" in raw.columns else np.nan,
            "label_source": raw["label_source"].values if "label_source" in raw.columns else "main_run",
            "digest_hid_messages": raw["digest_hid_messages"].fillna(False).astype(bool).values
            if "digest_hid_messages" in raw.columns else False,
            "source_label_version": raw["schema_version"].fillna("v2_mapped_to_v3").values
            if "schema_version" in raw.columns else "v2_mapped_to_v3",
        })
    else:
        sigs = raw["signals"].map(lambda x: list(x) if isinstance(x, (list, tuple, np.ndarray)) else [])
        df = pd.DataFrame({
            "thread_id": raw["thread_id"].astype("int64").values,
            "client": raw["client"].astype("string").str.upper().values,
            "owner": raw["owner"].astype("string").values if "owner" in raw.columns else None,
            "first": _to_naive_utc(raw["first"]).values if "first" in raw.columns else pd.NaT,
            "last": _to_naive_utc(raw["last"]).values if "last" in raw.columns else pd.NaT,
            "topic": raw["topic"].values,
            "subtopic": raw["subtopic"].values,
            "topic_2": raw["topic_2"].values if "topic_2" in raw.columns else None,
            "nature": raw["nature"].values if "nature" in raw.columns else None,
            "client_sentiment": raw["client_sentiment"].values,
            "signals": sigs.values,
            "any_client_friction": sigs.map(any_client_friction).astype(bool).values,
            "complaint_target": raw["complaint_target"].values if "complaint_target" in raw.columns else None,
            "complaint_severity": raw["complaint_severity"].values if "complaint_severity" in raw.columns else None,
            "praise_target": raw["praise_target"].values if "praise_target" in raw.columns else None,
            "reduce_reason": raw["reduce_reason"].values if "reduce_reason" in raw.columns else None,
            "client_status_pit": raw["client_status_pit"].values if "client_status_pit" in raw.columns else (
                raw["client_status"].values if "client_status" in raw.columns else None
            ),
            "summary": raw["summary"].astype("string").values if "summary" in raw.columns else None,
            "evidence": raw["evidence"].values if "evidence" in raw.columns else [None] * len(raw),
            "batch_num": np.nan,
            "label_source": raw["label_source"].values if "label_source" in raw.columns else SCHEMA_VERSION,
            "digest_hid_messages": False,
            "source_label_version": SCHEMA_VERSION,
        })

    ctx_path = thread_keys_path.parents[2] / "full_run" / "client_context.parquet"
    if ctx_path.exists():
        cc_th = pd.read_parquet(ctx_path, columns=["thread_id", "client_status_pit"]).set_index("thread_id")["client_status_pit"]
        df["client_status_pit"] = df["thread_id"].map(cc_th).combine_first(df["client_status_pit"])
    # Normalize any legacy retrospective statuses to strictly causal taxonomy
    _causal_map = {"prospect_at_time": "not_yet_staffed", "never_staffed": "not_yet_staffed",
                   "boomerang_inactive": "former_client"}
    df["client_status_pit"] = df["client_status_pit"].replace(_causal_map)

    df["churn_risk_v3"] = [
        churn_risk_v3(s, sent, sev, rr, cs)
        for s, sent, sev, rr, cs in zip(
            df["signals"], df["client_sentiment"], df["complaint_severity"],
            df["reduce_reason"], df["client_status_pit"],
        )
    ]
    df = df.merge(tk, on="thread_id", how="left")
    return df


def _extract_evidence_quote(ev, signal: str) -> str | None:
    if isinstance(ev, dict):
        q = ev.get(signal)
        return str(q) if q else None
    return None


def _determine_month_bounds(
    work: Path,
    ms_ts: pd.Series,
    lab: pd.DataFrame,
    min_month_arg: str | None,
    max_month_arg: str | None,
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Determine corpus [min_month, max_month] from logged email dates (avoiding ancient quoted outliers)."""
    if min_month_arg and max_month_arg:
        return pd.Timestamp(min_month_arg + "-01"), pd.Timestamp(max_month_arg + "-01")

    email_meta = work / "pipeline" / "email.parquet"
    raw_emails = work / "pipeline" / "raw_emails.parquet"
    if raw_emails.exists():
        d = pd.to_datetime(pd.read_parquet(raw_emails, columns=["logged_date"])["logged_date"], errors="coerce").dropna()
    elif email_meta.exists():
        d = pd.to_datetime(pd.read_parquet(email_meta, columns=["timestamp"])["timestamp"], errors="coerce").dropna()
    else:
        d = pd.to_datetime(lab["last"], errors="coerce").dropna()

    lo = d.min().to_period("M").to_timestamp() if len(d) else ms_ts.dropna().min().to_period("M").to_timestamp()
    hi = d.max().to_period("M").to_timestamp() if len(d) else ms_ts.dropna().max().to_period("M").to_timestamp()
    if min_month_arg:
        lo = pd.Timestamp(min_month_arg + "-01")
    if max_month_arg:
        hi = pd.Timestamp(max_month_arg + "-01")
    return lo, hi


def _build_signal_events(
    lab: pd.DataFrame,
    sig_msgs: pd.DataFrame,
    ms_times: pd.DataFrame,
) -> pd.DataFrame:
    """Create message-timestamped signal events (zero backward leakage).

    Uses exact message timestamps from `signal_messages.parquet` whenever a (thread_id, signal)
    has message-level rows; otherwise falls back to the thread's `last` message timestamp.
    """
    # Map mkey -> UTC timestamp from message_signals
    mkey_ts = ms_times.drop_duplicates("mkey").set_index("mkey")["ts"]

    sm = sig_msgs.copy()
    sm["thread_id"] = sm["th"].astype("int64")
    sm["event_ts"] = sm["mkey"].map(mkey_ts).fillna(_to_naive_utc(sm["sent"]))

    # Attach client and restrict to signals actually present in the thread's v3 signals list
    lab_idx = lab.set_index("thread_id")
    sm["client"] = sm["thread_id"].map(lab_idx["client"])
    sm["thread_last"] = sm["thread_id"].map(lab_idx["last"])
    sm["event_ts"] = sm["event_ts"].fillna(sm["thread_last"])

    # Build set of active (thread_id, signal) from v3 labels
    active_pairs: list[tuple[int, str, str, pd.Timestamp]] = []
    for r in lab.itertuples():
        if not r.signals or pd.isna(r.client):
            continue
        for s in r.signals:
            active_pairs.append((int(r.thread_id), str(s), str(r.client), r.last))
    pairs_df = pd.DataFrame(active_pairs, columns=["thread_id", "signal", "client", "thread_last"])
    if pairs_df.empty:
        return pd.DataFrame(columns=["thread_id", "client", "signal", "mkey", "event_ts", "ts_source", "quote"])

    # Keep only signal_messages rows whose (thread_id, signal) is still active in v3 labels
    valid_keys = set(zip(pairs_df["thread_id"], pairs_df["signal"]))
    sm_keep = sm[[(int(t), str(s)) in valid_keys for t, s in zip(sm["thread_id"], sm["signal"])]].copy()
    sm_keep = sm_keep[["thread_id", "client", "signal", "mkey", "event_ts", "quote"]].copy()
    sm_keep["ts_source"] = "signal_messages"

    covered = set(zip(sm_keep["thread_id"], sm_keep["signal"]))
    uncovered = pairs_df[[(int(t), str(s)) not in covered for t, s in zip(pairs_df["thread_id"], pairs_df["signal"])]].copy()
    if len(uncovered):
        ev_map = lab_idx["evidence"].to_dict()
        uncovered["mkey"] = None
        uncovered["event_ts"] = uncovered["thread_last"]
        uncovered["quote"] = [
            _extract_evidence_quote(ev_map.get(t), s)
            for t, s in zip(uncovered["thread_id"], uncovered["signal"])
        ]
        uncovered["ts_source"] = "thread_last_fallback"
        events = pd.concat(
            [sm_keep, uncovered[["thread_id", "client", "signal", "mkey", "event_ts", "quote", "ts_source"]]],
            ignore_index=True,
        )
    else:
        events = sm_keep

    events["month"] = _to_month_start(events["event_ts"])
    return events


def build_client_month_features(
    work: Path,
    lab: pd.DataFrame,
    sig_events: pd.DataFrame,
    ms: pd.DataFrame,
    resp: pd.DataFrame,
    unans: pd.DataFrame,
    sm_staff: pd.DataFrame,
    cc: ClientContext,
    min_month: pd.Timestamp,
    max_month: pd.Timestamp,
) -> pd.DataFrame:
    """Build client_month_features.parquet (grain: client x month)."""
    all_months = pd.date_range(min_month, max_month, freq="MS")

    # 1. Message-level activity (filtered to corpus window)
    ms_c = ms[ms["client"].notna() & ms["month"].between(min_month, max_month)].copy()
    ms_c["is_client"] = ms_c["party"].isin(CLIENT_PARTIES)
    ms_c["is_cs"] = ms_c["party"].eq("cloudstaff")
    ms_c["is_staff"] = ms_c["party"].eq("cs_staff")
    ms_c["words"] = ms_c["own"].fillna("").str.split().str.len().where(ms_c["is_client"], 0)
    ms_c["has_apology"] = ms_c["apology"].notna()
    ms_c["apol_delay"] = ms_c["apology"].eq("delay")
    ms_c["apol_error"] = ms_c["apology"].eq("error")
    ms_c["ckw"] = ms_c["complaint_kw"].fillna(False).astype(bool)

    # First-seen month per (client, client_sender) across ALL history in ms (not just window) for new-contact turnover
    cs_all = ms[ms["client"].notna() & ms["party"].isin(CLIENT_PARTIES) & ms["from_email"].notna()].copy()
    cs_all["sender"] = cs_all["from_email"].str.lower()
    first_sender_month = cs_all.groupby(["client", "sender"])["month"].min().rename("first_m").reset_index()
    # A sender is a "new_client_sender" in month m if m == first_m AND the client already had at least one sender in an earlier month
    client_first_sender = first_sender_month.groupby("client")["first_m"].min().rename("client_first_m")
    first_sender_month = first_sender_month.merge(client_first_sender, on="client", how="left")
    new_senders = (
        first_sender_month[
            (first_sender_month["first_m"] > first_sender_month["client_first_m"])
            & first_sender_month["first_m"].between(min_month, max_month)
        ]
        .groupby(["client", "first_m"])["sender"]
        .nunique()
        .rename("new_client_senders")
        .reset_index()
        .rename(columns={"first_m": "month"})
    )

    # 2. Build continuous monthly spine for all clients active in emails or engagements during [min_month, max_month]
    window_end = max_month + pd.offsets.MonthEnd(0)
    eng = cc.e.copy()
    eng_active = eng[(eng["start"] <= window_end) & (eng["end"].isna() | (eng["end"] >= min_month))]
    eng_first = eng_active.groupby("client")["start"].min().dt.to_period("M").dt.to_timestamp()
    msg_first = ms_c.groupby("client")["month"].min()
    clients_all = sorted(set(eng_first.index) | set(msg_first.index))

    spine_rows = []
    for cl in clients_all:
        candidates = [d for d in (eng_first.get(cl), msg_first.get(cl)) if pd.notna(d)]
        start_m = max(min_month, min(candidates)) if candidates else min_month
        for m in all_months:
            if m >= start_m:
                spine_rows.append((cl, m))
    df = pd.DataFrame(spine_rows, columns=["client", "month"])
    df["month_end"] = df["month"] + pd.offsets.MonthEnd(0)

    # 3. Point-in-time CRM context at month_end + in-month engagement/disengagement counts
    ctx = cc.at(df["client"], df["month_end"]).reset_index(drop=True)
    for col in ("active_headcount", "client_status_pit", "tenure_months",
                "headcount_delta_90d", "headcount_delta_180d", "spells", "capped_at_export"):
        df[col] = ctx[col].values

    eng["start_month"] = eng["start"].dt.to_period("M").dt.to_timestamp()
    eng["end_month"] = eng["end"].dt.to_period("M").dt.to_timestamp()
    starts_m = (
        eng[eng["start_month"].between(min_month, max_month)]
        .groupby(["client", "start_month"])
        .size()
        .rename("engagements_started_in_month")
        .reset_index()
        .rename(columns={"start_month": "month"})
    )
    ends_m = (
        eng[eng["end_month"].notna() & eng["end_month"].between(min_month, max_month)]
        .groupby(["client", "end_month"])
        .size()
        .rename("disengagements_in_month")
        .reset_index()
        .rename(columns={"end_month": "month"})
    )
    df = df.merge(starts_m, on=["client", "month"], how="left")
    df = df.merge(ends_m, on=["client", "month"], how="left")

    # 4. Aggregate message-level volume features
    mg = ms_c.groupby(["client", "month"]).agg(
        total_msgs=("mkey", "size"),
        client_msgs=("is_client", "sum"),
        cs_msgs=("is_cs", "sum"),
        staff_msgs=("is_staff", "sum"),
        active_threads=("thread_id", "nunique"),
        client_words=("words", "sum"),
        apology_msgs=("has_apology", "sum"),
        apology_delay_msgs=("apol_delay", "sum"),
        apology_error_msgs=("apol_error", "sum"),
        complaint_kw_msgs=("ckw", "sum"),
    ).reset_index()

    u_client = (
        ms_c[ms_c["is_client"] & ms_c["from_email"].notna()]
        .groupby(["client", "month"])["from_email"]
        .nunique()
        .rename("unique_client_senders")
        .reset_index()
    )
    u_cs = (
        ms_c[ms_c["is_cs"] & ms_c["from_email"].notna()]
        .groupby(["client", "month"])["from_email"]
        .nunique()
        .rename("unique_cs_senders")
        .reset_index()
    )
    for part in (mg, u_client, u_cs, new_senders):
        df = df.merge(part, on=["client", "month"], how="left")

    # 5. Reply-time features (plausible pairs only, bucketed by client_sent_utc month)
    r_ok = resp[resp["plausible"].fillna(False) & resp["client"].notna()].copy()
    r_ok["client"] = r_ok["client"].astype("string").str.upper()
    r_ok["month"] = _to_month_start(r_ok["client_sent_utc"])
    r_ok = r_ok[r_ok["month"].between(min_month, max_month)]
    if len(r_ok):
        rg = r_ok.groupby(["client", "month"])["hours"].agg(
            plausible_replies="size",
            reply_hours_p50="median",
            reply_hours_p90=lambda s: float(np.percentile(s, 90)),
            reply_hours_mean="mean",
            reply_within_4h_rate=lambda s: float((s <= 4.0).mean()),
            reply_within_24h_rate=lambda s: float((s <= 24.0).mean()),
        ).reset_index()
        df = df.merge(rg, on=["client", "month"], how="left")
    else:
        for col in ("plausible_replies", "reply_hours_p50", "reply_hours_p90",
                    "reply_hours_mean", "reply_within_4h_rate", "reply_within_24h_rate"):
            df[col] = np.nan

    # 6. Unanswered client threads (bucketed by last_client_sent month)
    un = unans[unans["client"].notna()].copy()
    un["client"] = un["client"].astype("string").str.upper()
    un["month"] = _to_month_start(un["last_client_sent"])
    un = un[un["month"].between(min_month, max_month)]
    if len(un):
        ug = un.groupby(["client", "month"]).agg(
            unanswered_threads=("thread_id", "nunique"),
            unanswered_no_followup_threads=("followup", lambda s: int(s.eq("none").sum())),
        ).reset_index()
        df = df.merge(ug, on=["client", "month"], how="left")
    else:
        df["unanswered_threads"] = 0
        df["unanswered_no_followup_threads"] = 0

    # 7. Labelled thread sentiment, topics, key subtopics, churn_risk_v3 (bucketed by thread `last` month)
    lt = lab[lab["client"].notna()].copy()
    lt["month"] = _to_month_start(lt["last"])
    lt = lt[lt["month"].between(min_month, max_month)]
    if len(lt):
        lg = lt.groupby(["client", "month"]).agg(
            labelled_threads=("thread_id", "nunique"),
            sent_positive_threads=("client_sentiment", lambda s: int(s.eq("positive").sum())),
            sent_neutral_threads=("client_sentiment", lambda s: int(s.eq("neutral").sum())),
            sent_negative_threads=("client_sentiment", lambda s: int(s.eq("negative").sum())),
            sent_mixed_threads=("client_sentiment", lambda s: int(s.eq("mixed").sum())),
            churn_risk_v3_high_threads=("churn_risk_v3", lambda s: int(s.eq("high").sum())),
            churn_risk_v3_medium_threads=("churn_risk_v3", lambda s: int(s.eq("medium").sum())),
        ).reset_index()
        df = df.merge(lg, on=["client", "month"], how="left")

        # 14 BU topics
        t_piv = (
            lt.groupby(["client", "month", "topic"])["thread_id"]
            .nunique()
            .unstack(fill_value=0)
        )
        for tname in TOPICS:
            col = f"topic_{tname}_threads"
            if tname not in t_piv.columns:
                t_piv[tname] = 0
            t_piv = t_piv.rename(columns={tname: col})
        t_piv = t_piv[[f"topic_{tname}_threads" for tname in TOPICS]].reset_index()
        df = df.merge(t_piv, on=["client", "month"], how="left")

        # Key operational subtopics
        st_sub = lt[lt["subtopic"].isin(KEY_SUBTOPICS)]
        if len(st_sub):
            st_piv = (
                st_sub.groupby(["client", "month", "subtopic"])["thread_id"]
                .nunique()
                .unstack(fill_value=0)
            )
            for sname in KEY_SUBTOPICS:
                if sname not in st_piv.columns:
                    st_piv[sname] = 0
            st_piv = st_piv.rename(columns={s: f"subtopic_{s}_threads" for s in KEY_SUBTOPICS}).reset_index()
            df = df.merge(st_piv, on=["client", "month"], how="left")
        else:
            for sname in KEY_SUBTOPICS:
                df[f"subtopic_{sname}_threads"] = 0
    else:
        for col in ("labelled_threads", "sent_positive_threads", "sent_neutral_threads",
                    "sent_negative_threads", "sent_mixed_threads",
                    "churn_risk_v3_high_threads", "churn_risk_v3_medium_threads"):
            df[col] = 0
        for tname in TOPICS:
            df[f"topic_{tname}_threads"] = 0
        for sname in KEY_SUBTOPICS:
            df[f"subtopic_{sname}_threads"] = 0

    # 8. Message-timestamped signals (all 15 v3 signals + composite any_client_friction)
    se = sig_events[sig_events["month"].between(min_month, max_month)].copy()
    if len(se):
        sig_th = (
            se.groupby(["client", "month", "signal"])["thread_id"]
            .nunique()
            .unstack(fill_value=0)
        )
        sig_msg = (
            se.groupby(["client", "month", "signal"])
            .size()
            .unstack(fill_value=0)
        )
        for sname in SIGNALS:
            if sname not in sig_th.columns:
                sig_th[sname] = 0
            if sname not in sig_msg.columns:
                sig_msg[sname] = 0
        sig_th = sig_th[list(SIGNALS)].rename(columns={s: f"sig_{s}_threads" for s in SIGNALS}).reset_index()
        sig_msg = sig_msg[list(SIGNALS)].rename(columns={s: f"sig_{s}_msgs" for s in SIGNALS}).reset_index()
        df = df.merge(sig_th, on=["client", "month"], how="left")
        df = df.merge(sig_msg, on=["client", "month"], how="left")

        fric_th = (
            se[se["signal"].isin(FRICTION_SIGNALS)]
            .groupby(["client", "month"])["thread_id"]
            .nunique()
            .rename("sig_any_client_friction_threads")
            .reset_index()
        )
        ts_cov = (
            se.groupby(["client", "month", "ts_source"])
            .size()
            .unstack(fill_value=0)
            .reset_index()
        )
        for src_col, out_col in (
            ("signal_messages", "signal_events_exact_msg_ts"),
            ("thread_last_fallback", "signal_events_thread_last_fallback"),
        ):
            if src_col not in ts_cov.columns:
                ts_cov[src_col] = 0
            ts_cov = ts_cov.rename(columns={src_col: out_col})
        ts_cov = ts_cov[["client", "month", "signal_events_exact_msg_ts", "signal_events_thread_last_fallback"]]
        df = df.merge(fric_th, on=["client", "month"], how="left")
        df = df.merge(ts_cov, on=["client", "month"], how="left")
    else:
        for sname in SIGNALS:
            df[f"sig_{sname}_threads"] = 0
            df[f"sig_{sname}_msgs"] = 0
        df["sig_any_client_friction_threads"] = 0
        df["signal_events_exact_msg_ts"] = 0
        df["signal_events_thread_last_fallback"] = 0

    # 9. Staff mentions breadth (linked mentions only, bucketed by message `when` month)
    if len(sm_staff):
        st_m = sm_staff[sm_staff["month"].between(min_month, max_month)].copy()
        stg = st_m.groupby(["client", "month"]).agg(
            staff_mentioned_unique=("csid", "nunique"),
            staff_mention_events=("csid", "size"),
        ).reset_index()
        # Cross with thread labels for perf/attendance & praised staff breadth
        lab_sig_map = lab.set_index("thread_id")["signals"].to_dict()
        lab_pt_map = lab.set_index("thread_id")["praise_target"].to_dict()
        st_m["sigs"] = st_m["thread_id"].map(lab_sig_map)
        st_m["is_perf_att"] = st_m["sigs"].map(
            lambda x: bool(set(x) & {"staff_performance_issue", "staff_attendance_issue"})
            if isinstance(x, (list, tuple, np.ndarray)) else False
        )
        st_m["is_praised_staff"] = [
            ("praise" in list(s) and pt in ("staff", "both"))
            if isinstance(s, (list, tuple, np.ndarray)) else False
            for s, pt in zip(st_m["sigs"], st_m["thread_id"].map(lab_pt_map))
        ]
        st_pa = (
            st_m[st_m["is_perf_att"]]
            .groupby(["client", "month"])["csid"]
            .nunique()
            .rename("staff_perf_or_attend_unique")
            .reset_index()
        )
        st_pr = (
            st_m[st_m["is_praised_staff"]]
            .groupby(["client", "month"])["csid"]
            .nunique()
            .rename("staff_praised_unique")
            .reset_index()
        )
        for part in (stg, st_pa, st_pr):
            df = df.merge(part, on=["client", "month"], how="left")
    else:
        for col in ("staff_mentioned_unique", "staff_mention_events",
                    "staff_perf_or_attend_unique", "staff_praised_unique"):
            df[col] = 0

    # 10. Zero-fill integer count columns & compute derived rates and causal trailing-90d trends
    float_cols = {
        "tenure_months", "reply_hours_p50", "reply_hours_p90", "reply_hours_mean",
        "reply_within_4h_rate", "reply_within_24h_rate",
    }
    meta_cols = {"client", "month", "month_end", "client_status_pit", "capped_at_export"}
    for col in df.columns:
        if col not in float_cols and col not in meta_cols:
            df[col] = df[col].fillna(0).astype("int64")

    df = df.sort_values(["client", "month"]).reset_index(drop=True)

    # Strictly causal trailing-90d (prior 3 full months: m-3, m-2, m-1)
    g_cl = df.groupby("client", sort=False)
    df["client_msgs_trail_90d_avg"] = g_cl["client_msgs"].transform(
        lambda s: s.shift(1).rolling(3, min_periods=1).mean()
    )
    df["total_msgs_trail_90d_avg"] = g_cl["total_msgs"].transform(
        lambda s: s.shift(1).rolling(3, min_periods=1).mean()
    )
    df["client_vol_ratio_vs_90d"] = np.where(
        df["client_msgs_trail_90d_avg"].notna(),
        (df["client_msgs"] + 0.5) / (df["client_msgs_trail_90d_avg"] + 0.5),
        np.nan,
    )
    df["total_vol_ratio_vs_90d"] = np.where(
        df["total_msgs_trail_90d_avg"].notna(),
        (df["total_msgs"] + 0.5) / (df["total_msgs_trail_90d_avg"] + 0.5),
        np.nan,
    )
    df["silence_ratio"] = np.where(
        df["client_msgs_trail_90d_avg"].fillna(0) >= 1.0,
        1.0 - np.clip(df["client_msgs"] / df["client_msgs_trail_90d_avg"], 0.0, 1.0),
        0.0,
    )
    df["is_silent_active_month"] = (
        (df["client_msgs"] == 0)
        & (df["active_headcount"] > 0)
        & (df["client_msgs_trail_90d_avg"].fillna(0) >= 1.0)
    )

    def _consec_zero(s: pd.Series) -> pd.Series:
        out = []
        run = 0
        for v in s:
            run = run + 1 if v == 0 else 0
            out.append(run)
        return pd.Series(out, index=s.index, dtype="int64")

    df["consecutive_silent_months"] = g_cl["client_msgs"].transform(_consec_zero)

    # Rates & shares
    df = df.copy()
    lt_den = df["labelled_threads"].replace(0, np.nan)
    hc_den = df["active_headcount"].replace(0, np.nan)
    rates = pd.DataFrame({
        "sent_positive_share": df["sent_positive_threads"] / lt_den,
        "sent_negative_share": df["sent_negative_threads"] / lt_den,
        "sent_neg_or_mixed_share": (df["sent_negative_threads"] + df["sent_mixed_threads"]) / lt_den,
        "sig_any_client_friction_rate": df["sig_any_client_friction_threads"] / lt_den,
        "sig_any_client_friction_per_seat": df["sig_any_client_friction_threads"] / hc_den,
        "staff_mentioned_share_of_headcount": df["staff_mentioned_unique"] / hc_den,
    }, index=df.index)
    df = pd.concat([df, rates], axis=1)

    return df


def build_staff_month_features(
    sm_staff: pd.DataFrame,
    lab: pd.DataFrame,
    cc: ClientContext,
    min_month: pd.Timestamp,
    max_month: pd.Timestamp,
) -> pd.DataFrame:
    """Build staff_month_features.parquet (grain: csid x client x month)."""
    st = sm_staff[sm_staff["month"].between(min_month, max_month)].copy()
    if st.empty:
        return pd.DataFrame(columns=["csid", "client", "month"])

    st["is_sender"] = st["kind"].eq("sender")
    st["is_recipient"] = st["kind"].eq("recipient")
    st["is_named"] = st["kind"].isin(["full_name", "name"])

    base = st.groupby(["csid", "client", "month"]).agg(
        staff_name=("staff_name", "first"),
        username=("username", "first"),
        mention_events=("mkey", "size"),
        sender_msgs=("is_sender", "sum"),
        recipient_msgs=("is_recipient", "sum"),
        named_mentions=("is_named", "sum"),
        threads_involved=("thread_id", "nunique"),
    ).reset_index()

    # Thread-level label join per (csid, client, month, thread_id)
    pairs = st[["csid", "client", "month", "thread_id"]].drop_duplicates()
    lab_cols = [
        "thread_id", "topic", "client_sentiment", "signals", "any_client_friction",
        "complaint_target", "complaint_severity", "praise_target",
    ]
    j = pairs.merge(lab[lab_cols], on="thread_id", how="inner")

    if len(j):
        sig_sets = [set(x) if isinstance(x, (list, tuple, np.ndarray)) else set() for x in j["signals"]]
        j["has_praise"] = ["praise" in s for s in sig_sets]
        j["praise_target_staff"] = [
            ("praise" in s) and (pt in ("staff", "both")) for s, pt in zip(sig_sets, j["praise_target"])
        ]
        j["praise_target_cloudstaff"] = [
            ("praise" in s) and (pt == "cloudstaff") for s, pt in zip(sig_sets, j["praise_target"])
        ]
        j["has_complaint"] = ["complaint" in s for s in sig_sets]
        j["complaint_target_staff"] = [
            ("complaint" in s) and (ct in ("staff", "both")) for s, ct in zip(sig_sets, j["complaint_target"])
        ]
        j["complaint_with_staff_issue"] = [
            ("complaint" in s) and (
                bool(s & {"staff_performance_issue", "staff_attendance_issue"}) or t == "staff_performance"
            )
            for s, t in zip(sig_sets, j["topic"])
        ]
        j["sig_perf"] = ["staff_performance_issue" in s for s in sig_sets]
        j["sig_att"] = ["staff_attendance_issue" in s for s in sig_sets]
        j["sig_concern"] = ["staff_concern" in s for s in sig_sets]
        j["sig_reduce"] = ["reduce_staff" in s for s in sig_sets]
        j["sig_replace"] = ["replacement_staff" in s for s in sig_sets]
        j["neg_sent"] = j["client_sentiment"].isin(["negative", "mixed"])
        j["pos_sent"] = j["client_sentiment"].eq("positive")

        jg = j.groupby(["csid", "client", "month"]).agg(
            labelled_threads=("thread_id", "nunique"),
            praise_threads=("has_praise", "sum"),
            praise_target_staff_threads=("praise_target_staff", "sum"),
            praise_target_cloudstaff_threads=("praise_target_cloudstaff", "sum"),
            complaint_threads=("has_complaint", "sum"),
            complaint_target_staff_threads=("complaint_target_staff", "sum"),
            complaint_with_staff_issue_threads=("complaint_with_staff_issue", "sum"),
            staff_performance_issue_threads=("sig_perf", "sum"),
            staff_attendance_issue_threads=("sig_att", "sum"),
            staff_concern_threads=("sig_concern", "sum"),
            reduce_staff_threads=("sig_reduce", "sum"),
            replacement_staff_threads=("sig_replace", "sum"),
            any_client_friction_threads=("any_client_friction", "sum"),
            negative_sentiment_threads=("neg_sent", "sum"),
            positive_sentiment_threads=("pos_sent", "sum"),
        ).reset_index()
        out = base.merge(jg, on=["csid", "client", "month"], how="left")
    else:
        out = base
        for col in (
            "labelled_threads", "praise_threads", "praise_target_staff_threads",
            "praise_target_cloudstaff_threads", "complaint_threads", "complaint_target_staff_threads",
            "complaint_with_staff_issue_threads", "staff_performance_issue_threads",
            "staff_attendance_issue_threads", "staff_concern_threads", "reduce_staff_threads",
            "replacement_staff_threads", "any_client_friction_threads",
            "negative_sentiment_threads", "positive_sentiment_threads",
        ):
            out[col] = 0

    # Engagement & disengagement status in month from SC Engagement List
    eng = cc.e[["csid", "client", "start", "end"]].dropna(subset=["csid"]).copy()
    eng["csid"] = eng["csid"].astype(str)
    out["csid"] = out["csid"].astype(str)
    out["month_end"] = out["month"] + pd.offsets.MonthEnd(0)

    ej = out[["csid", "client", "month", "month_end"]].merge(eng, on=["csid", "client"], how="left")
    ej["engaged"] = (ej["start"] <= ej["month_end"]) & (ej["end"].isna() | (ej["end"] >= ej["month"]))
    ej["disengaged"] = ej["end"].notna() & (ej["end"] >= ej["month"]) & (ej["end"] <= ej["month_end"])
    ef = ej.groupby(["csid", "client", "month"]).agg(
        engaged_in_month=("engaged", "any"),
        disengaged_in_month=("disengaged", "any"),
    ).reset_index()
    out = out.merge(ef, on=["csid", "client", "month"], how="left")
    out = out.drop(columns=["month_end"])

    skip = {"csid", "client", "month", "staff_name", "username", "engaged_in_month", "disengaged_in_month"}
    for col in out.columns:
        if col not in skip:
            out[col] = out[col].fillna(0).astype("int64")
    out["engaged_in_month"] = out["engaged_in_month"].fillna(False).astype(bool)
    out["disengaged_in_month"] = out["disengaged_in_month"].fillna(False).astype(bool)
    return out.sort_values(["month", "client", "csid"]).reset_index(drop=True)


def build_alerts_queue(
    lab: pd.DataFrame,
    sig_events: pd.DataFrame,
    ms: pd.DataFrame,
    unans: pd.DataFrame,
    cat: pd.DataFrame,
    thread_keys: pd.DataFrame,
    thread_staff: pd.DataFrame,
    cc: ClientContext,
    overdue_days: int = 2,
) -> pd.DataFrame:
    """Build alerts_queue.parquet strictly deduplicated on (thread_key, mkey, signal)."""
    now_utc = pd.Timestamp(datetime.now(timezone.utc))

    # Lookup helpers
    tk_map = thread_keys.set_index("thread_id")["thread_key"].to_dict()
    staff_map = (
        thread_staff.groupby("thread_id")["csid"]
        .agg(lambda s: sorted({str(x) for x in s.dropna()}))
        .to_dict()
        if len(thread_staff) else {}
    )

    # Last client message (or last message) per thread for fallback mkey when signal_messages has no row
    ms_sorted = ms.sort_values(["thread_id", "ts", "pos"], ascending=[True, True, False])
    last_client_msg = (
        ms_sorted[ms_sorted["party"].isin(CLIENT_PARTIES)]
        .groupby("thread_id")
        .tail(1)
        .set_index("thread_id")
    )
    last_any_msg = ms_sorted.groupby("thread_id").tail(1).set_index("thread_id")

    def fallback_mkey(th: int) -> str:
        if th in last_client_msg.index:
            return str(last_client_msg.at[th, "mkey"])
        if th in last_any_msg.index:
            return str(last_any_msg.at[th, "mkey"])
        return f"thread:{th}"

    # Pre-index signal_events by (thread_id, signal)
    se_by_ts: dict[tuple[int, str], list[dict]] = {}
    for r in sig_events.itertuples():
        se_by_ts.setdefault((int(r.thread_id), str(r.signal)), []).append({
            "mkey": r.mkey,
            "event_ts": r.event_ts,
            "quote": r.quote,
            "ts_source": r.ts_source,
        })

    rows: list[dict] = []
    for r in lab.itertuples():
        sigs = set(r.signals) if isinstance(r.signals, (list, tuple, np.ndarray)) else set()
        if not sigs:
            continue
        th = int(r.thread_id)
        tkey = r.thread_key if pd.notna(r.thread_key) else tk_map.get(th, f"th:{th}")

        triggers: list[tuple[str, str, str]] = []  # (signal, alert_rule, priority)
        if r.complaint_severity == "severe_escalation" and "complaint" in sigs:
            triggers.append(("complaint", "severe_escalation", "critical"))
        for s in ALERT_SIGNALS_CRITICAL:
            if s in sigs:
                # Respect b000-b049 competitor mask on v2 labels (unless fulltext_relabel)
                if (
                    s == "competitor_or_insourcing"
                    and pd.notna(r.batch_num)
                    and r.batch_num < 50
                    and r.label_source != "fulltext_relabel"
                ):
                    continue
                triggers.append((s, s, "critical"))
        for s in ALERT_SIGNALS_HIGH:
            if s in sigs:
                triggers.append((s, s, "high"))

        for sig, rule, prio in triggers:
            evs = se_by_ts.get((th, sig)) or [{
                "mkey": None,
                "event_ts": r.last,
                "quote": _extract_evidence_quote(r.evidence, sig),
                "ts_source": "thread_last_fallback",
            }]
            for ev in evs:
                mk = str(ev["mkey"]) if ev["mkey"] is not None and pd.notna(ev["mkey"]) else fallback_mkey(th)
                rows.append({
                    "thread_key": str(tkey),
                    "thread_id": th,
                    "mkey": mk,
                    "signal": sig,
                    "alert_rule": rule,
                    "priority": prio,
                    "event_utc": pd.Timestamp(ev["event_ts"]) if pd.notna(ev["event_ts"]) else pd.NaT,
                    "client": str(r.client) if pd.notna(r.client) else None,
                    "owner": str(r.owner) if pd.notna(r.owner) else None,
                    "topic": r.topic,
                    "subtopic": r.subtopic,
                    "client_sentiment": r.client_sentiment,
                    "complaint_severity": r.complaint_severity,
                    "complaint_target": r.complaint_target,
                    "quote": str(ev["quote"]) if ev["quote"] is not None and pd.notna(ev["quote"]) else None,
                    "summary": str(r.summary) if pd.notna(r.summary) else None,
                    "staff_csids": staff_map.get(th, []),
                    "source_label_version": r.source_label_version,
                    "quote_source": "signal_messages" if ev["ts_source"] == "signal_messages" else "thread_evidence",
                })

    # Overdue unanswered client threads (followup == "none", substantive client email, existing client at time)
    max_data_ts = ms["ts"].dropna().max()
    cutoff = max_data_ts - pd.Timedelta(days=overdue_days) if pd.notna(max_data_ts) else pd.NaT
    un = unans[unans["followup"].eq("none") & unans["client"].notna()].copy()
    if len(un):
        un["client"] = un["client"].astype("string").str.upper()
        un["last_ts"] = _to_naive_utc(un["last_client_sent"])
        if pd.notna(cutoff):
            un = un[un["last_ts"] <= cutoff]
        cat_info = cat.set_index("thread_id")[["words_client", "complaint_kw_msgs", "apologies", "owner", "topic", "subject"]]
        un = un.join(cat_info, on="thread_id", how="left")
        substantive = (
            (un["words_client"].fillna(0) >= OVERDUE_MIN_WORDS)
            | (un["complaint_kw_msgs"].fillna(0) > 0)
            | (un["apologies"].fillna(0) > 0)
        )
        un = un[substantive].copy()
        if len(un):
            u_ctx = cc.at(un["client"], un["last_ts"]).reset_index(drop=True)
            un["client_status_pit"] = u_ctx["client_status_pit"].values
            un["active_headcount"] = u_ctx["active_headcount"].values
            un = un[un["client_status_pit"].eq("existing_client")].copy()
            for r in un.itertuples():
                th = int(r.thread_id)
                tkey = tk_map.get(th, f"th:{th}")
                mk = fallback_mkey(th)
                snippet = None
                if th in last_client_msg.index:
                    own_txt = last_client_msg.at[th, "own"]
                    if isinstance(own_txt, str) and own_txt.strip():
                        snippet = own_txt.strip()[:160]
                rows.append({
                    "thread_key": str(tkey),
                    "thread_id": th,
                    "mkey": mk,
                    "signal": "overdue_unanswered",
                    "alert_rule": "overdue_unanswered",
                    "priority": "high",
                    "event_utc": r.last_ts,
                    "client": str(r.client),
                    "owner": str(r.owner) if pd.notna(r.owner) else None,
                    "topic": str(r.topic) if pd.notna(r.topic) else None,
                    "subtopic": None,
                    "client_sentiment": None,
                    "complaint_severity": None,
                    "complaint_target": None,
                    "quote": snippet,
                    "summary": str(r.note) if pd.notna(r.note) else None,
                    "staff_csids": staff_map.get(th, []),
                    "source_label_version": "pipeline_followup",
                    "quote_source": "unanswered_snippet",
                })

    if not rows:
        return pd.DataFrame(columns=[
            "thread_key", "thread_id", "mkey", "signal", "alert_rule", "priority", "event_utc",
            "client", "client_status_pit", "active_headcount", "owner", "topic", "subtopic",
            "client_sentiment", "complaint_severity", "complaint_target", "quote", "summary",
            "staff_csids", "source_label_version", "quote_source", "created_utc",
        ])

    df = pd.DataFrame(rows)
    # Attach strictly causal point-in-time client context as of event_utc
    ctx = cc.at(df["client"], df["event_utc"], causal=True).reset_index(drop=True)
    df["client_status_pit"] = ctx["client_status_pit"].values
    df["active_headcount"] = ctx["active_headcount"].values
    df["created_utc"] = now_utc

    # Filter prospect / non-existing client false alarms on competitor_or_insourcing and churn_threat
    # (consistent with schema_v3.churn_risk_v3 and overdue_unanswered)
    drop_non_client = df["signal"].isin(["competitor_or_insourcing", "churn_threat"]) & ~df["client_status_pit"].eq("existing_client")
    df = df[~drop_non_client].copy()

    # Prioritize critical > high and signal_messages > thread_evidence before deduplicating on (thread_key, mkey, signal)
    prio_rank = {"critical": 0, "high": 1}
    src_rank = {"signal_messages": 0, "thread_evidence": 1, "unanswered_snippet": 2}
    df["_pr"] = df["priority"].map(prio_rank).fillna(9)
    df["_sr"] = df["quote_source"].map(src_rank).fillna(9)
    df = (
        df.sort_values(["_pr", "_sr", "event_utc"], ascending=[True, True, False])
        .drop_duplicates(["thread_key", "mkey", "signal"], keep="first")
        .drop(columns=["_pr", "_sr"])
    )
    assert not df.duplicated(["thread_key", "mkey", "signal"]).any()

    cols = [
        "thread_key", "thread_id", "mkey", "signal", "alert_rule", "priority", "event_utc",
        "client", "client_status_pit", "active_headcount", "owner", "topic", "subtopic",
        "client_sentiment", "complaint_severity", "complaint_target", "quote", "summary",
        "staff_csids", "source_label_version", "quote_source", "created_utc",
    ]
    return df[cols].sort_values(["event_utc", "priority"], ascending=[False, True]).reset_index(drop=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build Multi-BU feature store and daily alerts queue")
    ap.add_argument("--work", type=Path, default=WORK)
    ap.add_argument("--labels", type=Path, default=None, help="Default: <work>/datasets/labels_v1.parquet")
    ap.add_argument("--out-dir", type=Path, default=None, help="Default: <work>/features")
    ap.add_argument("--min-month", default=None, help="Optional YYYY-MM lower bound")
    ap.add_argument("--max-month", default=None, help="Optional YYYY-MM upper bound")
    ap.add_argument("--overdue-days", type=int, default=2, help="Days before export max date for overdue_unanswered")
    args = ap.parse_args()

    t0 = time.time()
    work = args.work
    labels_path = args.labels or (work / "datasets" / "labels_v1.parquet")
    out_dir = args.out_dir or (work / "features")
    out_dir.mkdir(parents=True, exist_ok=True)

    print("loading inputs ...")
    tk = pd.read_parquet(work / "pipeline" / "threads" / "thread_keys.parquet", columns=["thread_id", "thread_key"])
    lab = load_v3_labels(labels_path, work / "pipeline" / "threads" / "thread_keys.parquet")
    sig_msgs = pd.read_parquet(work / "full_run" / "signal_messages.parquet")
    ms = pd.read_parquet(
        work / "pipeline" / "signals" / "message_signals.parquet",
        columns=["thread_id", "mkey", "pos", "sent", "sent_utc", "party", "from_email",
                 "thread_client", "apology", "complaint_kw", "own"],
    ).drop_duplicates(["thread_id", "mkey"])
    ms["client"] = ms["thread_client"].astype("string").str.upper()
    ms["ts"] = _to_naive_utc(ms["sent_utc"]).fillna(_to_naive_utc(ms["sent"]))
    ms["month"] = _to_month_start(ms["ts"])

    resp = pd.read_parquet(work / "pipeline" / "signals" / "responses.parquet")
    unans = pd.read_parquet(work / "pipeline" / "catalog" / "unanswered.parquet")
    cat = pd.read_parquet(work / "pipeline" / "catalog" / "thread_catalog.parquet")

    sm_raw = pd.read_parquet(
        work / "pipeline" / "staff_mentions" / "staff_mentions.parquet",
        columns=["thread_id", "mkey", "client", "when", "kind", "status", "csid", "staff_name", "username"],
    )
    sm_staff = sm_raw[sm_raw["status"].eq("linked") & sm_raw["csid"].notna()].copy()
    sm_staff["client"] = sm_staff["client"].astype("string").str.upper()
    sm_staff["month"] = _to_month_start(sm_staff["when"])
    ts_path = work / "pipeline" / "staff_mentions" / "thread_staff.parquet"
    thread_staff = pd.read_parquet(ts_path, columns=["thread_id", "csid"]) if ts_path.exists() else pd.DataFrame()

    cc = ClientContext()
    min_month, max_month = _determine_month_bounds(work, ms["ts"], lab, args.min_month, args.max_month)
    print(f"corpus month window: {min_month.strftime('%Y-%m')} .. {max_month.strftime('%Y-%m')}  ({time.time()-t0:.1f}s)")

    print("building message-timestamped signal events ...")
    sig_events = _build_signal_events(lab, sig_msgs, ms[["mkey", "ts"]])
    ts_src_counts = sig_events["ts_source"].value_counts().to_dict() if len(sig_events) else {}
    print(f"  signal events: {len(sig_events):,} ({ts_src_counts})")

    print("building client_month_features.parquet ...")
    cm = build_client_month_features(work, lab, sig_events, ms, resp, unans, sm_staff, cc, min_month, max_month)
    cm_path = out_dir / "client_month_features.parquet"
    cm.to_parquet(cm_path, compression="zstd")

    print("building staff_month_features.parquet ...")
    stf = build_staff_month_features(sm_staff, lab, cc, min_month, max_month)
    stf_path = out_dir / "staff_month_features.parquet"
    stf.to_parquet(stf_path, compression="zstd")

    print("building alerts_queue.parquet ...")
    al = build_alerts_queue(lab, sig_events, ms, unans, cat, tk, thread_staff, cc, overdue_days=args.overdue_days)
    al_path = out_dir / "alerts_queue.parquet"
    al.to_parquet(al_path, compression="zstd")

    manifest = {
        "built_utc": datetime.now(timezone.utc).isoformat(),
        "schema_version": SCHEMA_VERSION,
        "labels_source": str(labels_path),
        "month_window": [min_month.strftime("%Y-%m"), max_month.strftime("%Y-%m")],
        "signal_event_sources": ts_src_counts,
        "tables": {
            "client_month_features": {
                "path": str(cm_path),
                "rows": len(cm),
                "cols": len(cm.columns),
                "clients": int(cm["client"].nunique()),
                "months": int(cm["month"].nunique()),
                "silent_active_months": int(cm["is_silent_active_month"].sum()),
                "disengagements_in_window": int(cm["disengagements_in_month"].sum()),
            },
            "staff_month_features": {
                "path": str(stf_path),
                "rows": len(stf),
                "cols": len(stf.columns),
                "unique_staff": int(stf["csid"].nunique()) if len(stf) else 0,
                "clients": int(stf["client"].nunique()) if len(stf) else 0,
            },
            "alerts_queue": {
                "path": str(al_path),
                "rows": len(al),
                "by_signal": al["signal"].value_counts().to_dict() if len(al) else {},
                "by_priority": al["priority"].value_counts().to_dict() if len(al) else {},
                "unique_clients": int(al["client"].nunique()) if len(al) else 0,
            },
        },
        "elapsed_seconds": round(time.time() - t0, 1),
    }
    (out_dir / "features.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
