"""Canonical source-agnostic raw email schema (`raw_emails.parquet`) and ingestion adapters.

Decouples the HubSpot pipeline from HubSpot 2026 `.xlsx` quirks so 2021-2025 HubSpot exports
(xlsx, CSV, API) and future non-HubSpot sources feed one uniform table into `threads.py`.

Canonical schema (`RAW_EMAILS_SCHEMA`):
    source_system      string             e.g. "hubspot_xlsx", "hubspot_csv", "hubspot_api", "outlook"
    source_year        int16              export / calendar year (e.g. 2021..2026)
    source_row_id      string             unique row id within (source_system, source_year)
    logged_utc         timestamp[us,UTC]  exact UTC send/log time when has_exact_time is True; else null
    logged_date        date32             calendar date of the logged email
    has_exact_time     bool               True when the source carried a real time-of-day
    owner_username     string             Cloudstaff owner / HubSpot activity owner username (nullable)
    from_email         string             lowercase sender address if source provides it (nullable)
    to_emails          list<string>       lowercase recipient addresses if source provides them (nullable)
    cc_emails          list<string>       lowercase CC addresses if source provides them (nullable)
    subject            string             email subject line (nullable)
    body               string             full raw email text; literal "(blank)" / empty -> null
    body_chars         int32              character length of body (0 when body is null)
    native_thread_id   string             source-native thread/conversation id if available (nullable)
    native_company_id  string             source-native company/client id if available (nullable)

CLI:
    python ingest_schema.py from-legacy --meta email.parquet --body email_body.parquet --out raw_emails.parquet
    python ingest_schema.py from-csv --src 2021.csv 2022.csv --out raw_emails.parquet [--source-system hubspot_csv]
    python ingest_schema.py validate raw_emails.parquet
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA_VERSION = "raw_emails_v1"

RAW_EMAILS_SCHEMA = pa.schema([
    pa.field("source_system", pa.string(), nullable=False),
    pa.field("source_year", pa.int16(), nullable=False),
    pa.field("source_row_id", pa.string(), nullable=False),
    pa.field("logged_utc", pa.timestamp("us", tz="UTC"), nullable=True),
    pa.field("logged_date", pa.date32(), nullable=True),
    pa.field("has_exact_time", pa.bool_(), nullable=False),
    pa.field("owner_username", pa.string(), nullable=True),
    pa.field("from_email", pa.string(), nullable=True),
    pa.field("to_emails", pa.list_(pa.string()), nullable=True),
    pa.field("cc_emails", pa.list_(pa.string()), nullable=True),
    pa.field("subject", pa.string(), nullable=True),
    pa.field("body", pa.string(), nullable=True),
    pa.field("body_chars", pa.int32(), nullable=False),
    pa.field("native_thread_id", pa.string(), nullable=True),
    pa.field("native_company_id", pa.string(), nullable=True),
])

CANONICAL_COLUMNS = [f.name for f in RAW_EMAILS_SCHEMA]

EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
YEAR_RE = re.compile(r"\b(20\d{2})\b")
DATE_ONLY_STR_RE = re.compile(r"^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}\s*$")
BLANK_BODIES = {"", "(blank)", "null", "none"}

# Flexible column aliases for CSV / JSONL / HubSpot API exports (matched case-insensitively on stripped names)
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "source_row_id": (
        "source_row_id", "hs_object_id", "engagement_id", "record id", "record_id", "email_id", "id", "row",
    ),
    "timestamp": (
        "logged_utc", "hs_timestamp", "timestamp", "activity date", "activity_date", "createdate",
        "create date", "sent_at", "date", "sent_utc",
    ),
    "owner_username": (
        "owner_username", "username", "activity assigned to", "hubspot_owner_id", "owner", "owner_name",
    ),
    "from_email": (
        "from_email", "hs_email_from_email", "from", "from address", "sender", "sender_email",
    ),
    "to_emails": (
        "to_emails", "hs_email_to_email", "to", "to address", "recipients", "to_email",
    ),
    "cc_emails": (
        "cc_emails", "hs_email_cc_email", "cc", "cc address", "cc_email",
    ),
    "subject": (
        "subject", "email_subject", "hs_email_subject", "email subject",
    ),
    "body": (
        "body", "email_text", "hs_email_text", "email body", "body_text", "text", "hs_email_html",
    ),
    "native_thread_id": (
        "native_thread_id", "hs_email_thread_id", "thread_id", "conversation_id", "hs_conversation_id",
    ),
    "native_company_id": (
        "native_company_id", "associated company ids", "associated_company_ids", "company_id",
        "client_shortcode", "shortcode",
    ),
}


def parse_single_email(val) -> str | None:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    m = EMAIL_RE.search(str(val))
    return m.group(0).lower().rstrip(".") if m else None


def parse_email_list(val) -> list[str] | None:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, (list, tuple, np.ndarray)):
        raw = " ".join(str(x) for x in val if x is not None)
    else:
        raw = str(val)
    seen: list[str] = []
    for addr in EMAIL_RE.findall(raw):
        a = addr.lower().rstrip(".")
        if a not in seen:
            seen.append(a)
    return seen if seen else None


def clean_body(val) -> tuple[str | None, int]:
    """Normalize blank / '(blank)' bodies to (None, 0); otherwise return (text, len(text))."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None, 0
    s = str(val)
    if s.strip().lower() in BLANK_BODIES:
        return None, 0
    return s, len(s)


def infer_year(path: Path | str | None = None, dates: Iterable[dt.date | None] | None = None) -> int:
    if path is not None:
        m = YEAR_RE.search(Path(path).name)
        if m:
            return int(m.group(1))
    if dates is not None:
        yrs = [d.year for d in dates if d is not None]
        if yrs:
            return int(np.median(yrs))
    return dt.date.today().year


def parse_timestamp_value(val, assume_tz: str = "UTC") -> tuple[dt.datetime | None, dt.date | None, bool]:
    """Parse one timestamp/date value into (logged_utc, logged_date, has_exact_time).

    Handles:
      - datetime / pd.Timestamp (tz-aware or naive)
      - date-only strings ("2026-03-01") -> logged_utc=None, has_exact_time=False
      - epoch milliseconds (>1e11) or epoch seconds (>1e8) as int/float/digit string (HubSpot API)
      - ISO-8601 strings with or without timezone offset
    """
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None, None, False
    if isinstance(val, pd.Timestamp):
        if pd.isna(val):
            return None, None, False
        if val.tzinfo is not None:
            utc = val.tz_convert("UTC").to_pydatetime()
            return utc, utc.date(), True
        py = val.to_pydatetime()
        exact = (py.hour, py.minute, py.second, py.microsecond) != (0, 0, 0, 0)
        if exact:
            utc = pd.Timestamp(py).tz_localize(assume_tz).tz_convert("UTC").to_pydatetime()
            return utc, utc.date(), True
        return None, py.date(), False
    if isinstance(val, dt.datetime):
        if val.tzinfo is not None:
            utc = val.astimezone(dt.timezone.utc)
            return utc, utc.date(), True
        exact = (val.hour, val.minute, val.second, val.microsecond) != (0, 0, 0, 0)
        if exact:
            utc = pd.Timestamp(val).tz_localize(assume_tz).tz_convert("UTC").to_pydatetime()
            return utc, utc.date(), True
        return None, val.date(), False
    if isinstance(val, dt.date):
        return None, val, False

    s = str(val).strip()
    if not s or s.lower() in ("nat", "nan", "none", "null"):
        return None, None, False

    # Epoch ms / s (HubSpot v3 API hs_timestamp)
    if re.fullmatch(r"\d{10,13}(?:\.\d+)?", s):
        num = float(s)
        if num > 1e11:
            num /= 1000.0
        utc = dt.datetime.fromtimestamp(num, tz=dt.timezone.utc)
        return utc, utc.date(), True

    if DATE_ONLY_STR_RE.match(s):
        ts = pd.to_datetime(s, errors="coerce")
        if pd.isna(ts):
            return None, None, False
        return None, ts.date(), False

    ts = pd.to_datetime(s, errors="coerce", utc=False)
    if pd.isna(ts):
        return None, None, False
    if ts.tzinfo is not None:
        utc = ts.tz_convert("UTC").to_pydatetime()
        return utc, utc.date(), True
    py = ts.to_pydatetime()
    has_clock = bool(re.search(r"\d{1,2}:\d{2}", s))
    exact = has_clock or (py.hour, py.minute, py.second, py.microsecond) != (0, 0, 0, 0)
    if exact:
        utc = pd.Timestamp(py).tz_localize(assume_tz).tz_convert("UTC").to_pydatetime()
        return utc, utc.date(), True
    return None, py.date(), False


def records_to_arrow(records: dict[str, list]) -> pa.Table:
    """Build a schema-enforced PyArrow Table from a dict of canonical column lists."""
    n = len(records["source_row_id"])
    arrays = []
    for field in RAW_EMAILS_SCHEMA:
        col = records.get(field.name)
        if col is None:
            col = [None] * n
        arrays.append(pa.array(col, type=field.type))
    return pa.Table.from_arrays(arrays, schema=RAW_EMAILS_SCHEMA)


def _match_columns(cols: Iterable[str]) -> dict[str, str]:
    """Map canonical logical keys to actual column names using COLUMN_ALIASES."""
    by_lower = {c.strip().lower(): c for c in cols}
    found: dict[str, str] = {}
    for key, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in by_lower:
                found[key] = by_lower[alias]
                break
    return found


def from_legacy_parquet(
    meta_path: Path,
    body_path: Path,
    out_path: Path,
    source_system: str = "hubspot_xlsx",
    source_year: int | None = None,
    batch_rows: int = 25_000,
) -> dict:
    """Convert legacy extract_email.py outputs (email.parquet + email_body.parquet) to raw_emails.parquet.

    Streams bodies in batches so memory stays bounded even on 370k+ emails.
    """
    t0 = time.time()
    meta = pd.read_parquet(meta_path)
    if source_year is None:
        ts_sample = pd.to_datetime(meta["timestamp"], errors="coerce").dropna()
        source_year = infer_year(meta_path, ts_sample.dt.date if len(ts_sample) else None)

    # Index body_path by row in chunks? email_body.parquet is in shared-string order, not row order.
    # To avoid loading all 370k bodies into RAM at once, stream email_body.parquet row groups directly
    # and emit rows with bodies first, then emit rows that had no body entry (inline or empty).
    meta = meta.set_index("row", drop=False)
    has_inline = "email_text_inline" in meta.columns
    seen_rows: set[int] = set()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    writer = pq.ParquetWriter(out_path, RAW_EMAILS_SCHEMA, compression="zstd")

    def _emit_chunk(row_ids: list[int], raw_bodies: list[str | None]) -> int:
        sub = meta.loc[row_ids]
        ts_vals = sub["timestamp"].tolist() if "timestamp" in sub.columns else [None] * len(row_ids)
        owners = sub["Username"].tolist() if "Username" in sub.columns else [None] * len(row_ids)
        subjects = sub["email_subject"].tolist() if "email_subject" in sub.columns else [None] * len(row_ids)

        logged_utc: list[dt.datetime | None] = []
        logged_date: list[dt.date | None] = []
        has_exact: list[bool] = []
        bodies: list[str | None] = []
        body_chars: list[int] = []

        for tv, raw_b in zip(ts_vals, raw_bodies):
            u, d, ex = parse_timestamp_value(tv)
            logged_utc.append(u)
            logged_date.append(d)
            has_exact.append(ex)
            cb, clen = clean_body(raw_b)
            bodies.append(cb)
            body_chars.append(clen)

        n = len(row_ids)
        recs = {
            "source_system": [source_system] * n,
            "source_year": [int(source_year)] * n,
            "source_row_id": [f"{source_year}:{int(r)}" for r in row_ids],
            "logged_utc": logged_utc,
            "logged_date": logged_date,
            "has_exact_time": has_exact,
            "owner_username": [None if pd.isna(o) else str(o) for o in owners],
            "from_email": [None] * n,
            "to_emails": [None] * n,
            "cc_emails": [None] * n,
            "subject": [None if pd.isna(s) else str(s) for s in subjects],
            "body": bodies,
            "body_chars": body_chars,
            "native_thread_id": [None] * n,
            "native_company_id": [None] * n,
        }
        writer.write_table(records_to_arrow(recs))
        return n

    total = 0
    pf = pq.ParquetFile(body_path)
    buf_r: list[int] = []
    buf_b: list[str | None] = []
    for g in range(pf.num_row_groups):
        tbl = pf.read_row_group(g, columns=["row", "body"])
        r_list = tbl.column("row").to_pylist()
        b_list = tbl.column("body").to_pylist()
        for r, b in zip(r_list, b_list):
            ri = int(r)
            if ri in seen_rows or ri not in meta.index:
                continue
            seen_rows.add(ri)
            buf_r.append(ri)
            buf_b.append(b)
            if len(buf_r) >= batch_rows:
                total += _emit_chunk(buf_r, buf_b)
                buf_r.clear()
                buf_b.clear()
    if buf_r:
        total += _emit_chunk(buf_r, buf_b)
        buf_r.clear()
        buf_b.clear()

    # Remaining rows with no shared-string body (blank or inline)
    missing = [int(r) for r in meta.index if int(r) not in seen_rows]
    for i in range(0, len(missing), batch_rows):
        chunk_r = missing[i : i + batch_rows]
        if has_inline:
            chunk_b = [None if pd.isna(x) else str(x) for x in meta.loc[chunk_r, "email_text_inline"].tolist()]
        else:
            chunk_b = [None] * len(chunk_r)
        total += _emit_chunk(chunk_r, chunk_b)

    writer.close()
    elapsed = time.time() - t0
    mb = out_path.stat().st_size / 1e6
    print(f"wrote {out_path} ({total:,} rows, {mb:.1f} MB) in {elapsed:.1f}s")
    return {"rows": total, "source_year": source_year, "size_mb": round(mb, 2), "seconds": round(elapsed, 1)}


def from_tabular_files(
    sources: list[Path],
    out_path: Path,
    source_system: str = "hubspot_csv",
    source_year: int | None = None,
    assume_tz: str = "UTC",
    chunksize: int = 25_000,
) -> dict:
    """Convert one or more CSV / TSV / JSONL email exports into canonical raw_emails.parquet."""
    t0 = time.time()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    writer = pq.ParquetWriter(out_path, RAW_EMAILS_SCHEMA, compression="zstd")
    total = 0

    for src in sources:
        src = Path(src)
        ext = src.suffix.lower()
        if ext in (".jsonl", ".ndjson"):
            chunks = pd.read_json(src, lines=True, chunksize=chunksize)
        elif ext == ".tsv":
            chunks = pd.read_csv(src, sep="\t", dtype=str, chunksize=chunksize, keep_default_na=False)
        else:
            chunks = pd.read_csv(src, dtype=str, chunksize=chunksize, keep_default_na=False)

        file_row_offset = 0
        col_map: dict[str, str] | None = None
        yr = source_year

        for df in chunks:
            if col_map is None:
                col_map = _match_columns(df.columns)
                if "body" not in col_map and "subject" not in col_map:
                    raise ValueError(f"{src}: could not identify email columns from {list(df.columns)}")
            n = len(df)
            if not n:
                continue

            ts_col = col_map.get("timestamp")
            ts_raw = df[ts_col].tolist() if ts_col else [None] * n
            logged_utc: list[dt.datetime | None] = []
            logged_date: list[dt.date | None] = []
            has_exact: list[bool] = []
            for tv in ts_raw:
                u, d, ex = parse_timestamp_value(tv, assume_tz=assume_tz)
                logged_utc.append(u)
                logged_date.append(d)
                has_exact.append(ex)

            if yr is None:
                yr = infer_year(src, logged_date)

            rid_col = col_map.get("source_row_id")
            if rid_col:
                raw_ids = [
                    str(v).strip() if v not in (None, "") else f"{src.stem}:{file_row_offset + i + 1}"
                    for i, v in enumerate(df[rid_col].tolist())
                ]
                # Prefix with file stem only if multiple files share same year and numeric row IDs
                if len(sources) > 1 and all(x.isdigit() for x in raw_ids[:50]):
                    row_ids = [f"{src.stem}:{x}" for x in raw_ids]
                else:
                    row_ids = raw_ids
            else:
                row_ids = [f"{src.stem}:{file_row_offset + i + 1}" for i in range(n)]
            file_row_offset += n

            def _opt_str(key: str) -> list[str | None]:
                c = col_map.get(key)  # type: ignore[union-attr]
                if not c:
                    return [None] * n
                out = []
                for v in df[c].tolist():
                    if v is None or (isinstance(v, float) and np.isnan(v)):
                        out.append(None)
                    else:
                        s = str(v).strip()
                        out.append(s if s else None)
                return out

            body_col = col_map.get("body")
            raw_bodies = df[body_col].tolist() if body_col else [None] * n
            bodies: list[str | None] = []
            body_chars: list[int] = []
            for rb in raw_bodies:
                cb, clen = clean_body(rb)
                bodies.append(cb)
                body_chars.append(clen)

            from_col = col_map.get("from_email")
            to_col = col_map.get("to_emails")
            cc_col = col_map.get("cc_emails")

            recs = {
                "source_system": [source_system] * n,
                "source_year": [int(yr)] * n,
                "source_row_id": row_ids,
                "logged_utc": logged_utc,
                "logged_date": logged_date,
                "has_exact_time": has_exact,
                "owner_username": _opt_str("owner_username"),
                "from_email": [parse_single_email(v) for v in df[from_col].tolist()] if from_col else [None] * n,
                "to_emails": [parse_email_list(v) for v in df[to_col].tolist()] if to_col else [None] * n,
                "cc_emails": [parse_email_list(v) for v in df[cc_col].tolist()] if cc_col else [None] * n,
                "subject": _opt_str("subject"),
                "body": bodies,
                "body_chars": body_chars,
                "native_thread_id": _opt_str("native_thread_id"),
                "native_company_id": _opt_str("native_company_id"),
            }
            writer.write_table(records_to_arrow(recs))
            total += n

    writer.close()
    elapsed = time.time() - t0
    mb = out_path.stat().st_size / 1e6
    print(f"wrote {out_path} ({total:,} rows from {len(sources)} file(s), {mb:.1f} MB) in {elapsed:.1f}s")
    return {"rows": total, "files": len(sources), "size_mb": round(mb, 2), "seconds": round(elapsed, 1)}


def validate_raw_emails(path: Path) -> dict:
    """Validate schema, key uniqueness, and field invariants of a raw_emails.parquet file."""
    pf = pq.ParquetFile(path)
    schema = pf.schema_arrow
    errors: list[str] = []

    if schema.names != RAW_EMAILS_SCHEMA.names:
        errors.append(f"column mismatch: got {schema.names}, expected {RAW_EMAILS_SCHEMA.names}")
    else:
        for got, exp in zip(schema, RAW_EMAILS_SCHEMA):
            if got.type != exp.type:
                errors.append(f"type mismatch on {got.name}: got {got.type}, expected {exp.type}")

    meta_cols = [
        "source_system", "source_year", "source_row_id", "logged_utc", "logged_date",
        "has_exact_time", "owner_username", "from_email", "body_chars",
        "native_thread_id", "native_company_id",
    ]
    df = pd.read_parquet(path, columns=meta_cols)
    n = len(df)
    if n == 0:
        errors.append("table has 0 rows")

    for col in ("source_system", "source_year", "source_row_id", "has_exact_time", "body_chars"):
        nulls = int(df[col].isna().sum())
        if nulls:
            errors.append(f"{col} has {nulls:,} nulls")

    dups = int(df.duplicated(["source_system", "source_year", "source_row_id"]).sum())
    if dups:
        errors.append(f"{dups:,} duplicate (source_system, source_year, source_row_id) keys")

    bad_exact = int((df.has_exact_time & df.logged_utc.isna()).sum())
    if bad_exact:
        errors.append(f"{bad_exact:,} rows have has_exact_time=True but logged_utc is null")
    bad_non_exact = int((~df.has_exact_time & df.logged_utc.notna()).sum())
    if bad_non_exact:
        errors.append(f"{bad_non_exact:,} rows have has_exact_time=False but logged_utc is non-null")

    neg_chars = int((df.body_chars < 0).sum())
    if neg_chars:
        errors.append(f"{neg_chars:,} rows have negative body_chars")

    valid_dates = pd.to_datetime(df.logged_date, errors="coerce").dropna()
    summary = {
        "path": str(path),
        "schema_version": SCHEMA_VERSION,
        "rows": n,
        "row_groups": pf.num_row_groups,
        "size_mb": round(path.stat().st_size / 1e6, 2),
        "source_systems": df.source_system.value_counts().to_dict(),
        "source_years": {int(k): int(v) for k, v in df.source_year.value_counts().sort_index().items()},
        "date_min": str(valid_dates.min().date()) if len(valid_dates) else None,
        "date_max": str(valid_dates.max().date()) if len(valid_dates) else None,
        "has_exact_time_pct": round(float(df.has_exact_time.mean()) * 100, 2) if n else 0.0,
        "non_empty_body_rows": int((df.body_chars > 0).sum()),
        "empty_or_blank_body_rows": int((df.body_chars == 0).sum()),
        "with_from_email": int(df.from_email.notna().sum()),
        "with_native_thread_id": int(df.native_thread_id.notna().sum()),
        "with_native_company_id": int(df.native_company_id.notna().sum()),
        "unique_owners": int(df.owner_username.nunique(dropna=True)),
        "errors": errors,
        "ok": len(errors) == 0,
    }
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Canonical raw_emails.parquet schema & adapters")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_leg = sub.add_parser("from-legacy", help="Convert legacy email.parquet + email_body.parquet to raw_emails.parquet")
    p_leg.add_argument("--meta", type=Path, required=True)
    p_leg.add_argument("--body", type=Path, required=True)
    p_leg.add_argument("--out", type=Path, required=True)
    p_leg.add_argument("--source-system", default="hubspot_xlsx")
    p_leg.add_argument("--source-year", type=int, default=None)

    p_csv = sub.add_parser("from-csv", help="Convert CSV/TSV/JSONL export(s) to raw_emails.parquet")
    p_csv.add_argument("--src", type=Path, nargs="+", required=True)
    p_csv.add_argument("--out", type=Path, required=True)
    p_csv.add_argument("--source-system", default="hubspot_csv")
    p_csv.add_argument("--source-year", type=int, default=None)
    p_csv.add_argument("--assume-tz", default="UTC")
    p_csv.add_argument("--chunksize", type=int, default=25_000)

    p_val = sub.add_parser("validate", help="Validate a raw_emails.parquet file")
    p_val.add_argument("path", type=Path)

    args = ap.parse_args()
    if args.cmd == "from-legacy":
        from_legacy_parquet(args.meta, args.body, args.out, args.source_system, args.source_year)
    elif args.cmd == "from-csv":
        from_tabular_files(args.src, args.out, args.source_system, args.source_year, args.assume_tz, args.chunksize)
    elif args.cmd == "validate":
        res = validate_raw_emails(args.path)
        print(json.dumps(res, indent=2))
        if not res["ok"]:
            sys.exit(1)


if __name__ == "__main__":
    main()
