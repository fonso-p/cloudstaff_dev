"""Rebuild the calculated column of `NCNS.xlsx` in Python.

Both tabs ("NCNS" and the hidden older copy "NCNS (2)") have one formula column:

    A  Report Month   =EOMONTH($B2,-1)+1     first day of the month of Date

Every other column is a pasted value; the workbook has no external links.

Usage:
    python ncns.py                  # rebuild + check against Excel's cached values
    python ncns.py --out out.xlsx   # also write the rebuilt tabs
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "NCNS.xlsx"
SHEETS = ["NCNS", "NCNS (2)"]


def transform(sheet: _xl.Sheet) -> dict:
    return {"A": sheet.values["B"].map(_xl.month_start)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    tables = {}
    for name in SHEETS:
        sheet = _xl.read_sheet(args.path, name)
        rebuilt = transform(sheet)
        _xl.check(args.path.name, sheet, name, rebuilt, show=["B"])
        tables[name] = _xl.to_table(sheet, rebuilt)
    if args.out:
        _xl.write_out(tables, args.out)


if __name__ == "__main__":
    main()
