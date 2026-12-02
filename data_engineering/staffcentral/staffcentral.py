"""Rebuild the calculated column of `StaffCentral 09142026.xlsx` in Python.

The tab "StaffCentral 11162026" is a pasted StaffCentral export plus one formula
column, Tenure (BW). Days = End Date (AW) - New Hire Date (AT); when End Date
is blank or "0000-00-00 00:00:00" (still employed) it uses TODAY() instead:

    <=30 "1. 0-30 Days"     <=90 "2. 31-90 Days"     <=180 "3. 91-180 Days"
    <=365 "4. 181-365 Days" <=730 "5. 1-2 Years"     <=1095 "6. 2-3 Years"
    <=1460 "7. 3-4 Years"   <=1825 "8. 4-5 Years"    else "9. > 5 Years"

Any error (e.g. New Hire Date is text) gives "" (IFERROR).

Because of TODAY(), the cached values depend on the day Excel last
recalculated. The default --as-of is the workbook's last-saved date (from the
file properties), which is what the check needs; pass --as-of to refresh.

Usage:
    python staffcentral.py                         # rebuild + check
    python staffcentral.py --as-of 2026-12-02 --out out.csv
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "StaffCentral 09142026.xlsx"
SHEET = "StaffCentral 11162026"
BANDS = [
    (30, "1. 0-30 Days"),
    (90, "2. 31-90 Days"),
    (180, "3. 91-180 Days"),
    (365, "4. 181-365 Days"),
    (730, "5. 1-2 Years"),
    (1095, "6. 2-3 Years"),
    (1460, "7. 3-4 Years"),
    (1825, "8. 4-5 Years"),
]
ZERO_DATE = "0000-00-00 00:00:00"
LOCAL_TZ = "Asia/Manila"


def last_saved(path: Path) -> pd.Timestamp:
    """The workbook's last-saved date in local time (stands in for TODAY())."""
    core = zipfile.ZipFile(path).read("docProps/core.xml").decode()
    stamp = re.search(r"<dcterms:modified[^>]*>([^<]+)<", core).group(1)
    return pd.Timestamp(stamp).tz_convert(LOCAL_TZ).normalize().tz_localize(None)


def tenure(end, hire, today_serial: float) -> str:
    if _xl.is_blank(end) or _xl.excel_eq(end, ZERO_DATE):
        end_n = today_serial
    else:
        end_n = _xl.excel_number(end)
    hire_n = _xl.excel_number(hire)
    if end_n is None or hire_n is None:
        return ""
    days = end_n - hire_n
    for limit, label in BANDS:
        if days <= limit:
            return label
    return "9. > 5 Years"


def transform(sheet: _xl.Sheet, as_of: pd.Timestamp) -> dict:
    today = float(int(_xl.to_serial(as_of)))
    v = sheet.values
    return {"BW": pd.Series([tenure(e, h, today) for e, h in zip(v["AW"], v["AT"])], index=v.index)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--as-of", type=pd.Timestamp, help="date used for TODAY() (default: last-saved date)")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    sheet = _xl.read_sheet(args.path, SHEET)
    as_of = args.as_of or last_saved(args.path)
    print(f"TODAY() taken as {as_of.date()}")
    rebuilt = transform(sheet, as_of)
    _xl.check(args.path.name, sheet, SHEET, rebuilt, show=["AT", "AW"])
    if args.out:
        _xl.write_out({SHEET: _xl.to_table(sheet, rebuilt)}, args.out)


if __name__ == "__main__":
    main()
