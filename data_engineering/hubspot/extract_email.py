"""Export the `data email` tab of Hubspot 2026.xlsx to Parquet without loading the workbook.

The workbook is 811 MB zipped and its sharedStrings.xml is ~3.2 GB (almost all
email text), so openpyxl/pandas would need far more memory than we have. This
script streams the xlsx parts directly:

  1. stream xl/worksheets/<email sheet>.xml, keeping per row: row number and each
     cell's raw value (shared-string index for text cells);
  2. stream xl/sharedStrings.xml once; short columns (everything except the
     widest-text column) are resolved into a dict, and the body column is written
     out in batches as it streams, so the big text never sits in memory at once.

Writes two files: <out> (one row per sheet row, all columns except the body,
plus body_chars) and <out>_body.parquet (row, body) in shared-string order;
join on `row` (the Excel row number).

    python data_engineering/hubspot/extract_email.py --out email.parquet
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xl import DATA_DIR, EXCEL_EPOCH  # noqa: E402

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
SHEET = "data email"
BODY_COL = "F"


def sheet_part(z: zipfile.ZipFile, name: str) -> str:
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    rid = next(s.get(f"{RNS}id") for s in wb.iter(f"{NS}sheet") if s.get("name") == name)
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DATA_DIR / "Hubspot 2026.xlsx")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    t0 = time.time()
    z = zipfile.ZipFile(args.src)
    part = sheet_part(z, SHEET)

    # ---- pass 1: sheet cells
    header: dict[str, int] = {}
    rows: list[tuple[int, dict]] = []
    for r, cells in read_cells(z, part):
        if r == 1:
            header = {c: int(v) for c, (t, v) in cells.items()}
        else:
            rows.append((r, cells))
    cols = sorted(header, key=lambda c: (len(c), c))
    print(f"sheet: {len(rows):,} data rows, cols {cols}  ({time.time()-t0:.0f}s)")

    need_short: set[int] = set(header.values())
    body_rows: dict[int, list[int]] = defaultdict(list)  # sst index -> positions in `rows`
    no_body: list[int] = []
    for pos, (_, cells) in enumerate(rows):
        for c, (t, v) in cells.items():
            if t == "s":
                if c == BODY_COL:
                    body_rows[int(v)].append(pos)
                else:
                    need_short.add(int(v))
        if cells.get(BODY_COL, ("", ""))[0] != "s":
            no_body.append(pos)

    # ---- pass 2: shared strings. Bodies stream to <out>_body.parquet; the short
    # columns are resolved at the end (some indices appear late in the sst).
    short: dict[int, str] = {}
    body_len: dict[int, int] = {}
    body_path = args.out.with_name(args.out.stem + "_body.parquet")
    bschema = pa.schema([("row", pa.int32()), ("body", pa.string())])
    writer = pq.ParquetWriter(body_path, bschema, compression="zstd")
    batch_r: list[int] = []
    batch_b: list[str] = []

    def flush():
        if batch_r:
            writer.write_table(pa.table({"row": batch_r, "body": batch_b}, schema=bschema))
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
            if len(batch_r) >= 5000:
                flush()
        if i % 50000 == 0 and i:
            print(f"  sst {i:,}  ({time.time()-t0:.0f}s)")
    flush()
    writer.close()

    def resolve(cells, c):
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

    names = {c: short[header[c]] for c in cols}
    print(f"header: {names}")
    recs = {"row": [r for r, _ in rows]}
    for c in cols:
        vals = [resolve(cells, c) for _, cells in rows]
        if c == "A":
            vals = [EXCEL_EPOCH + dt.timedelta(days=v) if isinstance(v, float) else None for v in vals]
        elif c == "B":
            vals = [int(v) if isinstance(v, float) else None for v in vals]
        elif c == BODY_COL:
            # non-shared-string bodies (numbers, inline) are kept here; shared ones live in _body
            vals = [None if (cells.get(c) or ("s",))[0] == "s" else (None if v is None else str(v))
                    for v, (_, cells) in zip(vals, rows)]
            recs[names[c] + "_inline"] = vals
            continue
        else:
            vals = [None if v is None else str(v) for v in vals]
        recs[names[c]] = vals
    recs["body_chars"] = [body_len.get(r) for r, _ in rows]
    meta = pa.table(recs)
    pq.write_table(meta, args.out, compression="zstd")
    print(f"wrote {args.out} ({args.out.stat().st_size/1e6:.0f} MB) and {body_path} "
          f"({body_path.stat().st_size/1e6:.0f} MB) in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
