"""Export the call, task and meeting tabs of Hubspot 2026.xlsx to Parquet (one file each).

Same streaming approach as extract_email.py: read the sheet XML for cell references, then
stream sharedStrings.xml once and keep only the strings these tabs use.

    python data_engineering/hubspot/extract_other.py --out-dir <dir>
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xl import DATA_DIR, EXCEL_EPOCH  # noqa: E402
from extract_email import iter_shared_strings, read_cells, sheet_part  # noqa: E402

SHEETS = {"call": "data call", "task": "data task", "meeting": "data meeting"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=DATA_DIR / "Hubspot 2026.xlsx")
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    t0 = time.time()
    z = zipfile.ZipFile(args.src)
    raw = {k: list(read_cells(z, sheet_part(z, name))) for k, name in SHEETS.items()}
    need = {int(v) for rows in raw.values() for _, cells in rows for t, v in cells.values() if t == "s"}
    sst = {}
    last = max(need)
    for i, text in iter_shared_strings(z):
        if i in need:
            sst[i] = text
        if i >= last:
            break
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for k, rows in raw.items():
        header = {c: sst[int(v)] if t == "s" else v for c, (t, v) in rows[0][1].items()}
        recs = []
        for r, cells in rows[1:]:
            rec = {"row": r}
            for c, name in header.items():
                tv = cells.get(c)
                if tv is None:
                    rec[name] = None
                    continue
                t, v = tv
                rec[name] = sst.get(int(v)) if t == "s" else v if t in ("str", "inlineStr", "e") else float(v)
            recs.append(rec)
        df = pd.DataFrame(recs)
        if "timestamp" in df:
            df["timestamp"] = df.timestamp.map(
                lambda v: EXCEL_EPOCH + dt.timedelta(days=v) if isinstance(v, float) else None)
        if "owner_id" in df:
            df["owner_id"] = pd.to_numeric(df.owner_id, errors="coerce").astype("Int64")
        df = df.astype({c: "string" for c in df.columns if df[c].dtype == object})
        df.to_parquet(args.out_dir / f"{k}.parquet")
        print(f"{k}: {len(df):,} rows, columns {list(header.values())}")
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
