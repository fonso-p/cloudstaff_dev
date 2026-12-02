"""Rebuild the calculated columns of `Staff NPS.xlsx` in Python.

The "Staff NPS (SC)" tab has seven formula columns. O is "Recommend
Cloudstaff" (0-10) and P is "Recommend Client" (0-10):

    A  Month               =EOMONTH(N2,-1)+1         first day of the month of Date Submitted
    R  CS Promoters        =IF(OR($O2=10,$O2=9),1,0)
    S  CS Passives         =IF(OR($O2=7,$O2=8),1,0)
    T  CS Detracters       =IF(OR($O2=6,$O2=5,...,$O2=1),1,0)
    U/V/W  Client ...      same three rules on P

Excel-specific behaviour kept on purpose: a score of 0 (and any value outside
1-10, e.g. 100 or 255) is in none of the three groups, so all flags are 0.

A has a formula on every row; R:W have formulas on 7,898 of 12,310 rows and
pasted values on the rest (left as they are).

Usage:
    python staff_nps.py                 # rebuild + check against Excel's cached values
    python staff_nps.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "Staff NPS.xlsx"
SHEET = "Staff NPS (SC)"
GROUPS = {"Promoters": (9, 10), "Passives": (7, 8), "Detracters": (1, 2, 3, 4, 5, 6)}


def _flag(score, allowed) -> int:
    return int(any(_xl.excel_eq(score, n) for n in allowed))


def transform(sheet: _xl.Sheet) -> dict:
    v = sheet.values
    out = {"A": v["N"].map(_xl.month_start)}
    for src, cols in (("O", "RST"), ("P", "UVW")):
        for col, allowed in zip(cols, GROUPS.values()):
            out[col] = v[src].map(lambda s, a=allowed: _flag(s, a))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    sheet = _xl.read_sheet(args.path, SHEET)
    rebuilt = transform(sheet)
    _xl.check(args.path.name, sheet, SHEET, rebuilt, show=["N", "O", "P"])
    if args.out:
        _xl.write_out({SHEET: _xl.to_table(sheet, rebuilt)}, args.out)


if __name__ == "__main__":
    main()
