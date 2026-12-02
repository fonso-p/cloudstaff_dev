"""Rebuild the calculated columns of `Late Payments.xlsx` in Python.

One tab per year (2023-2026) plus a "Mystaff" mapping tab (pasted values).
Each year tab has the client name in A, one column per month with the days
taken to pay, a "Terms" column (payment terms in days), then formulas:

    Mystaff Shortcode    =IFERROR(VLOOKUP($A2,Mystaff!$A:$D,2,0),"-")
    Mystaff Client name  =IFERROR(VLOOKUP($A2,Mystaff!$A:$D,3,0),"-")
    Region               =IFERROR(VLOOKUP($A2,Mystaff!$A:$D,4,0),"-")
    <one per month>      =IF(<month days> - $<Terms> > 0, 1, 0)     1 = paid late

The layout differs by year (2025+ adds "Short Code"; 2024 has 11 months), so
the script finds the month columns from the header row: the dated headers
before "Terms" are the inputs, the dated headers after "Region" are the flags,
paired in order.

Excel-specific behaviour kept on purpose:
  * VLOOKUP is exact, case-insensitive, first match;
  * blank month or Terms counts as 0, and number-like text (Terms is text on
    the 2024 tab) is turned into a number; any other text gives #VALUE!.

Usage:
    python late_payments.py                  # rebuild + check against Excel's cached values
    python late_payments.py --out out.xlsx   # also write the rebuilt tabs
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "Late Payments.xlsx"
YEAR_SHEETS = ["2023", "2024", "2025", "2026"]
LOOKUP_SHEET = "Mystaff"
LOOKUP_COLS = {"Mystaff Shortcode": "B", "Mystaff Client name": "C", "Region": "D"}


def mystaff_lookup(path: Path) -> dict[str, list]:
    """Client Name (casefolded) -> [B, C, D] of its first row on the Mystaff tab."""
    ms = _xl.read_sheet(path, LOOKUP_SHEET).values
    table: dict[str, list] = {}
    for _, r in ms.iterrows():
        if r["A"] is None:
            continue
        table.setdefault(_xl.excel_text(r["A"]).casefold(), [_xl.ref_value(r[c]) for c in "BCD"])
    return table


def _late(days, terms):
    a, b = _xl.excel_number(days), _xl.excel_number(terms)
    if a is None or b is None:
        return "#VALUE!"
    return 1 if a - b > 0 else 0


def transform(sheet: _xl.Sheet, lookup: dict[str, list]) -> dict:
    v = sheet.values
    letters = list(sheet.header)
    terms = sheet.letter("Terms")
    region = sheet.letter("Region")
    is_month = {k: isinstance(h, dt.datetime) for k, h in sheet.header.items()}
    inputs = [k for k in letters[: letters.index(terms)] if is_month[k]]
    flags = [k for k in letters[letters.index(region) + 1:] if is_month[k]]
    assert len(inputs) == len(flags), (inputs, flags)

    out = {}
    keys = v["A"].map(lambda x: _xl.excel_text(x).casefold())
    for i, name in enumerate(LOOKUP_COLS):
        col = sheet.letter(name)
        out[col] = keys.map(lambda k, i=i: lookup[k][i] if k in lookup else "-")
    for src, dst in zip(inputs, flags):
        out[dst] = pd.Series([_late(d, t) for d, t in zip(v[src], v[terms])], index=v.index)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    lookup = mystaff_lookup(args.path)
    tables = {}
    for name in YEAR_SHEETS:
        sheet = _xl.read_sheet(args.path, name)
        rebuilt = transform(sheet, lookup)
        _xl.check(args.path.name, sheet, name, rebuilt, show=["A"])
        tables[name] = _xl.to_table(sheet, rebuilt)
    if args.out:
        _xl.write_out(tables, args.out)


if __name__ == "__main__":
    main()
