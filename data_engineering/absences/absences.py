"""Rebuild the calculated columns of `Absences.xlsx` in Python.

The workbook has one tab, "Absences": a pasted attendance export plus two
formula columns that are identical:

    A  Report Month   =EOMONTH($C2,-1)+1     first day of the month of Date
    B  Month          =EOMONTH($C2,-1)+1     (same formula)

Every other column (C:Q) is a pasted value. The workbook has no external links
or connections.

Usage:
    python absences.py                 # rebuild + check against Excel's cached values
    python absences.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

WORKBOOK = Path(
    r"C:\Users\Alfonso(FonsoP)Panli\OneDrive - Cloudstaff Pty Ltd\Desktop"
    r"\Projects\Churn Analysis\Data Engineering\Absences.xlsx"
)
SHEET = "Absences"
DERIVED = ["Report Month", "Month"]


def load(path: Path = WORKBOOK) -> pd.DataFrame:
    """Read the raw tab. Formula columns come back as Excel's cached values."""
    return pd.read_excel(path, sheet_name=SHEET)


def month_start(dates: pd.Series) -> pd.Series:
    """EOMONTH(date, -1) + 1: the first day of the date's month."""
    return pd.to_datetime(dates, errors="coerce").dt.to_period("M").dt.to_timestamp()


def transform(df: pd.DataFrame) -> pd.DataFrame:
    """Return the Absences table with columns A and B recomputed."""
    out = df.copy()
    first = month_start(out["Date"])
    out["Report Month"] = first
    out["Month"] = first
    return out


def check(rebuilt: pd.DataFrame, cached: pd.DataFrame) -> bool:
    """Compare the rebuilt columns with the values Excel last calculated."""
    ok = True
    for col in DERIVED:
        a = rebuilt[col]
        b = pd.to_datetime(cached[col], errors="coerce")
        same = (a == b) | (a.isna() & b.isna())
        n_bad = int((~same).sum())
        print(f"{col}: {len(a) - n_bad}/{len(a)} rows match Excel")
        if n_bad:
            ok = False
            diff = rebuilt.loc[~same, ["Date", "CSID"]].assign(python=a[~same], excel=b[~same])
            print(diff.head(20).to_string())
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path, help="write the rebuilt table to .csv or .xlsx")
    args = ap.parse_args()

    raw = load(args.path)
    rebuilt = transform(raw)
    check(rebuilt, raw)

    if args.out:
        if args.out.suffix.lower() == ".xlsx":
            rebuilt.to_excel(args.out, index=False)
        else:
            rebuilt.to_csv(args.out, index=False)
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
