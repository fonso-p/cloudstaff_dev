"""Rebuild the calculated column of `Tardiness.xlsx` in Python.

The "Tardiness" tab has one formula column:

    A  Reporting Month   =EOMONTH($B2,-1)+1     first day of the month of Date

Every other column is a pasted value; the workbook has no external links.

Usage:
    python tardiness.py                 # rebuild + check against Excel's cached values
    python tardiness.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "Tardiness.xlsx"
SHEET = "Tardiness"


def transform(sheet: _xl.Sheet) -> dict:
    return {"A": sheet.values["B"].map(_xl.month_start)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    sheet = _xl.read_sheet(args.path, SHEET)
    rebuilt = transform(sheet)
    _xl.check(args.path.name, sheet, SHEET, rebuilt, show=["B"])
    if args.out:
        _xl.write_out({SHEET: _xl.to_table(sheet, rebuilt)}, args.out)


if __name__ == "__main__":
    main()
