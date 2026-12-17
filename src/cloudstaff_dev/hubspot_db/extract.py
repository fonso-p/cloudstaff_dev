"""Pull HubSpot activities from the SQL Server mirror into monthly Parquet files.

Layout under ROOT (= paths.LOCAL / "hubspot_db"):
    raw/<kind>/YYYY-MM.parquet   one file per activity kind per calendar month (UTC timestamp)
    raw/company_links.parquet    full dbo.EngagementCompanyAssociations
    raw/company.parquet          dbo.Company key columns (CompanyId -> name, domain, shortcode)
    raw/_manifest.jsonl          one line per pull: what, when, rows, max timestamp, seconds

Each month file is written to a temp name and renamed, so a failed pull never leaves half a file
and a re-run simply replaces that month.

Indexes (checked 2026-12-17): Engagements has (engagement_type, timestamp) -> monthly pulls per kind
are index seeks. EngagementCompanyAssociations is keyed (CompanyId, EngagementId), so it is pulled
whole and joined locally rather than joined per query.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import time
from pathlib import Path

import pandas as pd
import pymssql

from cloudstaff_dev.common import env, paths

ROOT = paths.LOCAL / "hubspot_db"
RAW = ROOT / "raw"
MANIFEST = RAW / "_manifest.jsonl"

COMMON = ["EngagementId", "engagement_type", "[timestamp]", "owner_id", "created_by_user_id",
          "activity_type", "engagement_source", "team_id", "hs_object_source"]

# Per kind: engagement_type value, extra columns, and the long-text columns to length-check.
KINDS: dict[str, dict] = {
    "email": {
        "type": "Email",
        "cols": ["email_direction", "email_status", "email_thread_id", "email_subject",
                 "email_from_email", "email_from_firstname", "email_from_lastname", "email_sender_email",
                 "email_to_email", "email_cc_email", "email_bcc_email", "email_sent_via",
                 "email_logged_from", "hs_incoming_email_is_out_of_office", "hs_email_body_redacted",
                 "hs_email_stripped_attachment_count"],
        "text": {"email_text": "et.email_text"},
    },
    "call": {
        "type": "Call",
        "cols": ["call_title", "call_direction", "hs_call_direction", "call_status", "hs_call_status",
                 "call_duration", "hs_call_disposition", "call_source", "call_has_transcript"],
        "text": {"call_body": "e.call_body", "hs_call_summary": "e.hs_call_summary"},
    },
    "meeting": {
        "type": "Meeting",
        "cols": ["meeting_title", "meeting_type", "meeting_outcome", "meeting_start_time",
                 "meeting_end_time", "meeting_location_type", "meeting_source", "hs_organizer_email",
                 "hs_all_attendee_emails"],
        "text": {"meeting_body": "e.meeting_body", "hs_meeting_summary": "e.hs_meeting_summary"},
    },
    "task": {
        "type": "Task",
        "cols": ["task_subject", "task_status", "task_type", "task_priority", "task_completion_date",
                 "hs_task_is_completed", "task_for_object_type", "hs_task_contact_email",
                 "hs_task_company_domain"],
        "text": {"task_body": "e.task_body"},
    },
    "note": {
        "type": "Note",
        "cols": [],
        "text": {"note_body": "e.note_body"},
    },
}

COMPANY_COLS = ["CompanyId", "CompanyName", "domain", "website", "shortcode", "mystaff_active",
                "active_mystaff_account", "createdate"]


def connect():
    conn = pymssql.connect(server=env.get("HUBSPOT_SERVER"), user=env.get("HUBSPOT_USERNAME"),
                           password=env.get("HUBSPOT_PASSWORD"), database=env.get("HUBSPOT_DATABASE"),
                           login_timeout=30, timeout=1800, tds_version="7.4")
    cur = conn.cursor()
    cur.execute("SET TEXTSIZE 2147483647")  # FreeTDS otherwise truncates (n)varchar(max) at ~64 KB
    return conn


def _fetch(conn, sql: str, params=(), batch: int = 5000, label: str = "") -> pd.DataFrame:
    cur = conn.cursor()
    t0 = time.time()
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description]
    rows = []
    while True:
        chunk = cur.fetchmany(batch)
        if not chunk:
            break
        rows.extend(chunk)
        if label:
            print(f"  {label}: {len(rows):,} rows, {time.time() - t0:,.0f}s", flush=True)
    df = pd.DataFrame(rows, columns=cols)
    for c in df.columns:  # pymssql returns Decimal for numeric(...) -> float for Parquet
        if df[c].dtype == object and df[c].map(lambda v: isinstance(v, decimal.Decimal)).any():
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def _write(df: pd.DataFrame, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    df.to_parquet(tmp, index=False, compression="zstd")
    os.replace(tmp, out)


def _log(entry: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    entry = {"pulled_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **entry}
    with open(MANIFEST, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def month_sql(kind: str) -> str:
    k = KINDS[kind]
    sel = [f"e.{c}" if not c.startswith("[") else f"e.{c}" for c in COMMON + k["cols"]]
    for name, expr in k["text"].items():
        sel += [f"{expr} AS {name}", f"DATALENGTH({expr})/2 AS {name}_chars_db"]
    join = "LEFT JOIN dbo.EngagementsEmailText et ON et.EngagementId = e.EngagementId" if kind == "email" else ""
    return (f"SELECT {', '.join(sel)}\nFROM dbo.Engagements e\n{join}\n"
            f"WHERE e.engagement_type = %s AND e.[timestamp] >= %s AND e.[timestamp] < %s\n"
            f"ORDER BY e.[timestamp], e.EngagementId")


CHUNK_DAYS = {"email": 7}  # emails are pulled a week at a time (smaller requests); others a month at a time


def month_bounds(month: str) -> tuple[dt.datetime, dt.datetime]:
    start = dt.datetime.strptime(month, "%Y-%m")
    return start, (start + dt.timedelta(days=32)).replace(day=1)


def is_complete(kind: str, month: str) -> bool:
    """True when the month file exists and was pulled after the month ended (so it cannot grow).

    A month pulled while still in progress (e.g. the current month) is re-pulled next time.
    Uses UTC wall-clock for the cut-off; HubSpot back-dated logging after that is caught by --force.
    """
    if not (RAW / kind / f"{month}.parquet").exists() or not MANIFEST.exists():
        return False
    _, end = month_bounds(month)
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        if e.get("what") == kind and e.get("month") == month and "error" not in e:
            if dt.datetime.fromisoformat(e["pulled_at"]).replace(tzinfo=None) >= end:
                return True
    return False


def pull_month(conn, kind: str, month: str) -> dict:
    """Pull one kind for one calendar month 'YYYY-MM' -> raw/<kind>/YYYY-MM.parquet."""
    start, end = month_bounds(month)
    t0 = time.time()
    step = dt.timedelta(days=CHUNK_DAYS.get(kind, 40))
    parts, a = [], start
    while a < end:
        b = min(a + step, end)
        parts.append(_fetch(conn, month_sql(kind), (KINDS[kind]["type"], a, b),
                            label=f"{kind} {a:%Y-%m-%d}..{b:%m-%d}"))
        a = b
    df = pd.concat(parts, ignore_index=True) if len(parts) > 1 else parts[0]
    # Text completeness: UTF-16 code units received must equal DATALENGTH/2 reported by the server
    # (compare in UTF-16, not len(): emoji are 1 Python char but 2 SQL Server code units).
    truncated = 0
    for name in KINDS[kind]["text"]:
        u16 = df[name].map(lambda s: len(s.encode("utf-16-le")) // 2 if isinstance(s, str) else None)
        exp = df.pop(f"{name}_chars_db")
        bad = u16.notna() & exp.notna() & (u16 != exp)
        truncated += int(bad.sum())
        df[f"{name}_chars"] = df[name].str.len().astype("Int64")
    _write(df, RAW / kind / f"{month}.parquet")
    info = {"what": kind, "month": month, "rows": len(df), "truncated_text": truncated,
            "max_ts": df["timestamp"].max() if len(df) else None, "secs": round(time.time() - t0, 1)}
    _log(info)
    return info


def pull_links(conn) -> dict:
    t0 = time.time()
    df = _fetch(conn, "SELECT EngagementId, CompanyId, LabelEngagementCompany FROM dbo.EngagementCompanyAssociations",
                batch=50000)
    _write(df, RAW / "company_links.parquet")
    info = {"what": "company_links", "rows": len(df), "secs": round(time.time() - t0, 1)}
    _log(info)
    return info


def pull_companies(conn) -> dict:
    t0 = time.time()
    df = _fetch(conn, f"SELECT {', '.join(COMPANY_COLS)} FROM dbo.Company", batch=50000)
    _write(df, RAW / "company.parquet")
    info = {"what": "company", "rows": len(df), "secs": round(time.time() - t0, 1)}
    _log(info)
    return info


def pull_range(first: str, last: str, kinds: list[str], force: bool = False) -> list[dict]:
    """Pull every (month, kind) in range. Skips complete months unless force; a failure is logged
    to the manifest and the run carries on (reconnecting first). Returns the failures."""
    failures, conn = [], connect()
    try:
        for m in months(first, last):
            for k in kinds:
                if not force and is_complete(k, m):
                    print(f"skip {k} {m} (complete)", flush=True)
                    continue
                try:
                    print(pull_month(conn, k, m), flush=True)
                except Exception as exc:  # noqa: BLE001 - log and continue with the next month
                    err = {"what": k, "month": m, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
                    _log(err)
                    failures.append(err)
                    print("FAILED", err, flush=True)
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
                    conn = connect()
    finally:
        conn.close()
    return failures


def months(first: str, last: str) -> list[str]:
    return [p.strftime("%Y-%m") for p in pd.period_range(first, last, freq="M")]
