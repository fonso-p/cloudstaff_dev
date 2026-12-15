"""Export the `data email` tab of HubSpot `.xlsx` export(s) to Parquet without loading the workbook.

The 2026 workbook is 811 MB zipped and its sharedStrings.xml is ~3.2 GB (almost all
email text), so openpyxl/pandas would need far more memory than we have. This
script streams the xlsx parts directly:

  1. stream xl/worksheets/<email sheet>.xml, keeping per row: row number and each
     cell's raw value (shared-string index for text cells);
  2. stream xl/sharedStrings.xml once; short columns (everything except the
     body column) are resolved into a dict, and bodies are streamed out in
     batches so the big text never sits in memory at once.

Supports two output modes (either or both):
  - Canonical `--raw-out raw_emails.parquet` (ingest_schema.RAW_EMAILS_SCHEMA),
    supporting multi-file `--src` inputs for 2021-2026 HubSpot exports.
  - Legacy `--out email.parquet` + `<out>_body.parquet` (single-file backward compat).

    python data_engineering/hubspot/extract_email.py --src "Hubspot 2026.xlsx" --out email.parquet
    python data_engineering/hubspot/extract_email.py --src "Hubspot 2021.xlsx" "Hubspot 2022.xlsx" --raw-out raw_emails.parquet
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xl import DATA_DIR, EXCEL_EPOCH  # noqa: E402
from ingest_schema import (  # noqa: E402
    RAW_EMAILS_SCHEMA,
    clean_body,
    infer_year,
    parse_email_list,
    parse_single_email,
    parse_timestamp_value,
    records_to_arrow,
)

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
SHEET = "data email"
DEFAULT_BODY_COL = "F"

HEADER_ROLES: dict[str, set[str]] = {
    "timestamp": {"timestamp", "hs_timestamp", "activity date", "date", "logged_utc"},
    "owner_id": {"owner_id", "hubspot_owner_id"},
    "owner_username": {"username", "owner_username", "activity assigned to", "owner"},
    "subject": {"email_subject", "hs_email_subject", "subject", "email subject"},
    "body": {"email_text", "hs_email_text", "body", "email body", "body_text"},
    "from_email": {"from_email", "hs_email_from_email", "from", "sender"},
    "to_emails": {"to_emails", "hs_email_to_email", "to", "recipients"},
    "cc_emails": {"cc_emails", "hs_email_cc_email", "cc"},
    "native_thread_id": {"native_thread_id", "hs_email_thread_id", "thread_id", "conversation_id"},
    "native_company_id": {"native_company_id", "associated company ids", "company_id", "shortcode"},
}


def sheet_part(z: zipfile.ZipFile, name: str) -> str:
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    sheets = list(wb.iter(f"{NS}sheet"))
    match = next((s for s in sheets if s.get("name") == name), None)
    if match is None:
        match = next((s for s in sheets if (s.get("name") or "").strip().lower() == name.lower()), None)
    if match is None:
        raise KeyError(f"sheet {name!r} not found; available: {[s.get('name') for s in sheets]}")
    rid = match.get(f"{RNS}id")
    target = next(r.get("Target") for r in rels if r.get("Id") == rid)
    return "xl/" + target.lstrip("/").removeprefix("xl/")


def col_of(ref: str) -> str:
    return ref.rstrip("0123456789")


def read_cells(z: zipfile.ZipFile, part: str):
    """Yield (row_number, {col: (type, raw)}) for every row in the sheet."""
    with z.open(part) as f:
        for _, el in ET.iterparse(f, events=("end",)):
            if el.tag != f"{NS}row":
                continue
            cells = {}
            for c in el.iter(f"{NS}c"):
                t = c.get("t", "n")
                if t == "inlineStr":
                    raw = "".join(x.text or "" for x in c.iter(f"{NS}t"))
                else:
                    v = c.find(f"{NS}v")
                    raw = v.text if v is not None else None
                if raw is not None:
                    cells[col_of(c.get("r"))] = (t, raw)
            yield int(el.get("r")), cells
            el.clear()


def iter_shared_strings(z: zipfile.ZipFile):
    """Yield (index, text) for each <si>, skipping phonetic runs."""
    i = 0
    with z.open("xl/sharedStrings.xml") as f:
        for ev, el in ET.iterparse(f, events=("end",)):
            if el.tag == f"{NS}si":
                parts = []
                for child in el:
                    if child.tag == f"{NS}t":
                        parts.append(child.text or "")
                    elif child.tag == f"{NS}r":
                        t = child.find(f"{NS}t")
                        if t is not None:
                            parts.append(t.text or "")
                yield i, "".join(parts)
                i += 1
                el.clear()
            elif el.tag in (f"{NS}r", f"{NS}t", f"{NS}rPh"):
                pass  # cleared with their <si>


def _detect_roles(names: dict[str, str]) -> dict[str, str]:
    roles: dict[str, str] = {}
    for col, nm in names.items():
        low = nm.strip().lower()
        for role, aliases in HEADER_ROLES.items():
            if low in aliases and role not in roles:
                roles[role] = col
    return roles


def _excel_timestamp(val) -> tuple[dt.datetime | None, dt.date | None, bool]:
    if isinstance(val, float):
        ts = EXCEL_EPOCH + dt.timedelta(days=val)
        exact = abs(val - round(val)) > 1e-6
        if exact:
            return ts.replace(tzinfo=dt.timezone.utc), ts.date(), True
        return None, ts.date(), False
    return parse_timestamp_value(val)


def extract_one_xlsx(
    src: Path,
    sheet_name: str = SHEET,
    legacy_out: Path | None = None,
    raw_writer: pq.ParquetWriter | None = None,
    source_system: str = "hubspot_xlsx",
    source_year: int | None = None,
    batch_rows: int = 5_000,
) -> int:
    """Stream one HubSpot `.xlsx` file into legacy parquet and/or an open raw_emails ParquetWriter."""
    t0 = time.time()
    z = zipfile.ZipFile(src)
    part = sheet_part(z, sheet_name)

    # ---- pass 1: sheet cells
    header_cells: dict[str, tuple[str, str]] = {}
    rows: list[tuple[int, dict]] = []
    for r, cells in read_cells(z, part):
        if r == 1:
            header_cells = cells
        else:
            rows.append((r, cells))
    cols = sorted(header_cells, key=lambda c: (len(c), c))
    print(f"[{src.name}] sheet: {len(rows):,} data rows, cols {cols}  ({time.time()-t0:.0f}s)")

    # Resolve header names first if any header cell is a shared string (small subset of sst)
    header_sst = {int(v) for t, v in header_cells.values() if t == "s"}
    header_short: dict[int, str] = {}
    if header_sst:
        max_h = max(header_sst)
        for i, text in iter_shared_strings(z):
            if i in header_sst:
                header_short[i] = text
            if i >= max_h:
                break
    names = {c: (header_short[int(v)] if t == "s" else v) for c, (t, v) in header_cells.items()}
    roles = _detect_roles(names)
    body_col = roles.get("body", DEFAULT_BODY_COL)
    print(f"[{src.name}] header: {names} (body_col={body_col})")

    need_short: set[int] = set(header_sst)
    body_rows: dict[int, list[int]] = defaultdict(list)  # sst index -> positions in `rows`
    for pos, (_, cells) in enumerate(rows):
        for c, (t, v) in cells.items():
            if t == "s":
                if c == body_col:
                    body_rows[int(v)].append(pos)
                else:
                    need_short.add(int(v))

    # ---- pass 2: shared strings.
    # For legacy_out, bodies stream straight to <out>_body.parquet while short columns collect in memory.
    # For raw_writer, we also need short columns resolved before emitting raw_emails rows; if legacy_out is
    # not requested we still spill bodies to a temporary body parquet (or stream via a 2-pass) OR simpler:
    # spill bodies into a temp zstd parquet if raw_writer is set and legacy_out is None, then join cleanly.
    short: dict[int, str] = {}
    body_len: dict[int, int] = {}
    tmp_body_path: Path | None = None
    if legacy_out is not None:
        body_path = legacy_out.with_name(legacy_out.stem + "_body.parquet")
        body_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        tmp_body_path = Path(tempfile.gettempdir()) / f"hs_extract_{src.stem}_{int(t0)}_body.parquet"
        body_path = tmp_body_path

    bschema = pa.schema([("row", pa.int32()), ("body", pa.string())])
    bwriter = pq.ParquetWriter(body_path, bschema, compression="zstd")
    batch_r: list[int] = []
    batch_b: list[str] = []

    def flush_body() -> None:
        if batch_r:
            bwriter.write_table(pa.table({"row": batch_r, "body": batch_b}, schema=bschema))
            batch_r.clear()
            batch_b.clear()

    for i, text in iter_shared_strings(z):
        if i in need_short:
            short[i] = text
        if i in body_rows:
            for pos in body_rows.pop(i):
                r = rows[pos][0]
                batch_r.append(r)
                batch_b.append(text)
                body_len[r] = len(text)
            if len(batch_r) >= batch_rows:
                flush_body()
        if i % 50000 == 0 and i:
            print(f"  sst {i:,}  ({time.time()-t0:.0f}s)")
    flush_body()
    bwriter.close()

    def resolve(cells, c: str | None):
        if not c:
            return None
        tv = cells.get(c)
        if tv is None:
            return None
        t, v = tv
        if t == "s":
            return short.get(int(v))
        if t in ("str", "inlineStr", "e"):
            return v
        if t == "b":
            return v == "1"
        return float(v)

    ts_col = roles.get("timestamp", "A" if "A" in names else None)
    oid_col = roles.get("owner_id", "B" if "B" in names else None)

    if legacy_out is not None:
        recs = {"row": [r for r, _ in rows]}
        for c in cols:
            vals = [resolve(cells, c) for _, cells in rows]
            if c == ts_col:
                vals = [EXCEL_EPOCH + dt.timedelta(days=v) if isinstance(v, float) else None for v in vals]
            elif c == oid_col:
                vals = [int(v) if isinstance(v, float) else None for v in vals]
            elif c == body_col:
                vals = [None if (cells.get(c) or ("s",))[0] == "s" else (None if v is None else str(v))
                        for v, (_, cells) in zip(vals, rows)]
                recs[names[c] + "_inline"] = vals
                continue
            else:
                vals = [None if v is None else str(v) for v in vals]
            recs[names[c]] = vals
        recs["body_chars"] = [body_len.get(r) for r, _ in rows]
        legacy_out.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.table(recs), legacy_out, compression="zstd")
        print(f"wrote {legacy_out} ({legacy_out.stat().st_size/1e6:.0f} MB) and {body_path} "
              f"({body_path.stat().st_size/1e6:.0f} MB) in {time.time()-t0:.0f}s")

    if raw_writer is not None:
        row_to_cells = {r: cells for r, cells in rows}
        # Infer year once from filename or a sample of timestamps
        yr = source_year
        if yr is None:
            sample_dates = [_excel_timestamp(resolve(cells, ts_col))[1] for _, cells in rows[:2000]]
            yr = infer_year(src, sample_dates)

        owner_col = roles.get("owner_username")
        subj_col = roles.get("subject")
        from_col = roles.get("from_email")
        to_col = roles.get("to_emails")
        cc_col = roles.get("cc_emails")
        tid_col = roles.get("native_thread_id")
        cid_col = roles.get("native_company_id")

        def emit_raw(rids: list[int], rbodies: list[str | None]) -> None:
            n = len(rids)
            logged_utc, logged_date, has_exact = [], [], []
            owners, froms, tos, ccs, subjs, tids, cids = [], [], [], [], [], [], []
            bodies, bchars = [], []
            for r, rb in zip(rids, rbodies):
                cells = row_to_cells[r]
                u, d, ex = _excel_timestamp(resolve(cells, ts_col))
                logged_utc.append(u)
                logged_date.append(d)
                has_exact.append(ex)
                o = resolve(cells, owner_col)
                owners.append(None if o is None else str(o))
                froms.append(parse_single_email(resolve(cells, from_col)))
                tos.append(parse_email_list(resolve(cells, to_col)))
                ccs.append(parse_email_list(resolve(cells, cc_col)))
                s = resolve(cells, subj_col)
                subjs.append(None if s is None else str(s))
                t = resolve(cells, tid_col)
                tids.append(None if t is None else str(t))
                ci = resolve(cells, cid_col)
                cids.append(None if ci is None else str(ci))
                cb, cl = clean_body(rb)
                bodies.append(cb)
                bchars.append(cl)
            raw_writer.write_table(records_to_arrow({
                "source_system": [source_system] * n,
                "source_year": [int(yr)] * n,
                "source_row_id": [f"{yr}:{r}" for r in rids],
                "logged_utc": logged_utc,
                "logged_date": logged_date,
                "has_exact_time": has_exact,
                "owner_username": owners,
                "from_email": froms,
                "to_emails": tos,
                "cc_emails": ccs,
                "subject": subjs,
                "body": bodies,
                "body_chars": bchars,
                "native_thread_id": tids,
                "native_company_id": cids,
            }))

        seen: set[int] = set()
        pf = pq.ParquetFile(body_path)
        buf_r, buf_b = [], []
        for g in range(pf.num_row_groups):
            tbl = pf.read_row_group(g, columns=["row", "body"])
            for r, b in zip(tbl.column("row").to_pylist(), tbl.column("body").to_pylist()):
                ri = int(r)
                if ri in seen or ri not in row_to_cells:
                    continue
                seen.add(ri)
                buf_r.append(ri)
                buf_b.append(b)
                if len(buf_r) >= batch_rows:
                    emit_raw(buf_r, buf_b)
                    buf_r.clear()
                    buf_b.clear()
        if buf_r:
            emit_raw(buf_r, buf_b)
            buf_r.clear()
            buf_b.clear()

        missing = [r for r, _ in rows if r not in seen]
        for i in range(0, len(missing), batch_rows):
            chunk_r = missing[i : i + batch_rows]
            chunk_b = []
            for r in chunk_r:
                tv = row_to_cells[r].get(body_col)
                if tv is None or tv[0] == "s":
                    chunk_b.append(None)
                else:
                    chunk_b.append(str(tv[1]))
            emit_raw(chunk_r, chunk_b)

    if tmp_body_path is not None and tmp_body_path.exists():
        tmp_body_path.unlink()
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stream HubSpot email xlsx export(s) to Parquet")
    ap.add_argument("--src", type=Path, nargs="+", default=[DATA_DIR / "Hubspot 2026.xlsx"],
                    help="One or more HubSpot .xlsx exports")
    ap.add_argument("--sheet", default=SHEET, help="Worksheet name (default: 'data email')")
    ap.add_argument("--out", type=Path, default=None,
                    help="Legacy output path (email.parquet + email_body.parquet; single --src only)")
    ap.add_argument("--raw-out", type=Path, default=None,
                    help="Canonical raw_emails.parquet output path (supports multi-file --src)")
    ap.add_argument("--source-system", default="hubspot_xlsx")
    ap.add_argument("--source-year", type=int, default=None,
                    help="Override source_year (default: inferred from each filename or dates)")
    args = ap.parse_args()

    if args.out is None and args.raw_out is None:
        ap.error("Provide at least one of --out (legacy) or --raw-out (canonical raw_emails.parquet)")
    if args.out is not None and len(args.src) > 1:
        ap.error("--out (legacy) supports only one --src file; use --raw-out for multi-file exports")

    t0 = time.time()
    raw_writer: pq.ParquetWriter | None = None
    if args.raw_out is not None:
        args.raw_out.parent.mkdir(parents=True, exist_ok=True)
        raw_writer = pq.ParquetWriter(args.raw_out, RAW_EMAILS_SCHEMA, compression="zstd")

    total = 0
    try:
        for src in args.src:
            total += extract_one_xlsx(
                src=src,
                sheet_name=args.sheet,
                legacy_out=args.out,
                raw_writer=raw_writer,
                source_system=args.source_system,
                source_year=args.source_year,
            )
    finally:
        if raw_writer is not None:
            raw_writer.close()

    if args.raw_out is not None:
        mb = args.raw_out.stat().st_size / 1e6
        print(f"wrote canonical {args.raw_out} ({total:,} rows from {len(args.src)} file(s), {mb:.1f} MB) in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

