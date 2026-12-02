"""Rebuild the calculated columns of `Client NPS.xlsx` in Python.

The workbook has one tab, "Sheet1": a pasted Microsoft Forms survey export plus
four formula columns, all built from the 0-10 answer in column T
("How likely are you to recommend us to a friend or colleague?"):

    C  Score       =IF($T2<=6,"Detractor",IF($T2<=8,"Passive","Promoter"))
    D  Detractor   =IF($C2=D$1,1,0)
    E  Passive     =IF($C2=E$1,1,0)
    F  Promoter    =IF($C2=F$1,1,0)

Excel-specific behaviour kept on purpose: a blank T counts as 0, so it scores
"Detractor".

Year, Period and the `_Shortcode`, `_Client Name`, `_Region` and
`_Account Manager` columns are typed-in values, not formulas, so they are
read as they are. The workbook has no external links or connections.

Usage:
    python client_nps.py                 # rebuild + check against Excel's cached values
    python client_nps.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

WORKBOOK = Path(
    r"C:\Users\Alfonso(FonsoP)Panli\OneDrive - Cloudstaff Pty Ltd\Desktop"
    r"\Projects\Churn Analysis\Data Engineering\Client NPS.xlsx"
)
SHEET = "Sheet1"
NPS_QUESTION = "How likely are you to recommend us to a friend or colleague?"
CATEGORIES = ["Detractor", "Passive", "Promoter"]
DERIVED = ["Score", *CATEGORIES]


def load(path: Path = WORKBOOK) -> pd.DataFrame:
    """Read the raw tab. Formula columns come back as Excel's cached values."""
    return pd.read_excel(path, sheet_name=SHEET)


def nps_category(answer: pd.Series) -> pd.Series:
    """Column C: 0-6 Detractor, 7-8 Passive, 9-10 Promoter (blank counts as 0)."""
    x = pd.to_numeric(answer, errors="coerce").fillna(0)
    return pd.Series(
        np.select([x <= 6, x <= 8], ["Detractor", "Passive"], "Promoter"),
        index=answer.index,
    )


def transform(df: pd.DataFrame) -> pd.DataFrame:
    """Return the Client NPS table with columns C:F recomputed."""
    out = df.copy()
    out["Score"] = nps_category(out[NPS_QUESTION])
    for cat in CATEGORIES:
        out[cat] = (out["Score"] == cat).astype(int)
    return out


def check(rebuilt: pd.DataFrame, cached: pd.DataFrame) -> bool:
    """Compare the rebuilt columns with the values Excel last calculated."""
    ok = True
    for col in DERIVED:
        a = rebuilt[col].astype(str)
        b = cached[col].astype(str)
        same = a == b
        n_bad = int((~same).sum())
        print(f"{col}: {len(a) - n_bad}/{len(a)} rows match Excel")
        if n_bad:
            ok = False
            diff = rebuilt.loc[~same, ["ID", NPS_QUESTION]].assign(python=a[~same], excel=b[~same])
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
    print(rebuilt["Score"].value_counts().to_string())

    if args.out:
        if args.out.suffix.lower() == ".xlsx":
            rebuilt.to_excel(args.out, index=False)
        else:
            rebuilt.to_csv(args.out, index=False)
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
