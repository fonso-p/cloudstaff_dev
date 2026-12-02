"""Rebuild the calculated columns of `Coaching Logs.xlsx` in Python.

The workbook's main tab, "Coaching Logs", is a pasted ticket export plus two
formula columns. Both read from the hidden "Engagement List" tab (a pasted
engagement export). This module rebuilds them:

    A  _Coaching Date    =IF($E2="","",VALUE(LEFT($E2,11)))
                         "04-Nov-2024 10:55AM" -> 2024-11-04 (time dropped)

    B  Client Shortcode  =IF($F2="","",IFERROR(INDEX(FILTER(
                             'Engagement List'!K,                       Shortcode
                             ('Engagement List'!A = $F2&"@cloudstaff.com")
                             * ($A2 >= 'Engagement List'!M)             Engagement Date
                             * ($A2 <= IF('Engagement List'!N="",       Disengagement Date
                                          DATE(9999,12,31), N))), 1),
                           "Not Found"))

So the shortcode is the client the staff member was engaged to on the coaching
day. Excel-specific behaviour kept on purpose:
  * the username match is case-insensitive (Excel "=" ignores case);
  * the start and end dates are inclusive, and a blank Disengagement Date
    means still engaged;
  * if several engagements match, the first one in Engagement List row order
    wins (INDEX(..., 1));
  * a row with no matching engagement gets "Not Found", and a row with a blank
    CS Username gets a blank value.

The "Engagement List 09012026" tab is an older snapshot that no formula uses.

Usage:
    python coaching_logs.py                 # rebuild + check against Excel's cached values
    python coaching_logs.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

WORKBOOK = Path(
    r"C:\Users\Alfonso(FonsoP)Panli\OneDrive - Cloudstaff Pty Ltd\Desktop"
    r"\Projects\Churn Analysis\Data Engineering\Coaching Logs.xlsx"
)
LOGS_SHEET = "Coaching Logs"
ENGAGEMENT_SHEET = "Engagement List"
EMAIL_DOMAIN = "@cloudstaff.com"
OPEN_END = pd.Timestamp("2262-04-11")  # Excel uses DATE(9999,12,31); pandas' max date stands in
NOT_FOUND = "Not Found"


def _blank(s: pd.Series) -> pd.Series:
    """True where Excel would treat the cell as "" (empty or blank text)."""
    return s.isna() | (s.astype(str).str.strip() == "")


def load(path: Path = WORKBOOK) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read the raw tabs. Formula columns come back as Excel's cached values."""
    logs = pd.read_excel(path, sheet_name=LOGS_SHEET)
    logs = logs.loc[:, ~logs.columns.astype(str).str.startswith("Unnamed")]  # empty AG:AN
    eng = pd.read_excel(path, sheet_name=ENGAGEMENT_SHEET)
    return logs, eng


def coaching_date(raw: pd.Series) -> pd.Series:
    """Column A: the first 11 characters of Coaching Date ('dd-Mon-yyyy') as a date."""
    text = raw.where(~_blank(raw)).astype("string").str.slice(0, 11)
    return pd.to_datetime(text, format="%d-%b-%Y", errors="coerce")


def client_shortcode(
    usernames: pd.Series, dates: pd.Series, eng: pd.DataFrame
) -> pd.Series:
    """Column B: the client shortcode of the engagement active on the coaching date."""
    e = pd.DataFrame(
        {
            "_key": eng["Username"].astype("string").str.casefold(),
            "_start": pd.to_datetime(eng["Engagement Date"], errors="coerce"),
            "_end": pd.to_datetime(eng["Disengagement Date"], errors="coerce").fillna(OPEN_END),
            "Shortcode": eng["Shortcode"],
        }
    )
    e["_row"] = range(len(e))  # sheet order, for INDEX(..., 1)

    q = pd.DataFrame(
        {
            "_key": (usernames.astype("string") + EMAIL_DOMAIN).str.casefold(),
            "_date": dates,
        },
        index=usernames.index,
    ).reset_index(names="_i")

    m = q.merge(e, on="_key", how="inner")
    m = m[(m["_date"] >= m["_start"]) & (m["_date"] <= m["_end"])]
    first = m.sort_values("_row").drop_duplicates("_i").set_index("_i")["Shortcode"]

    out = pd.Series(NOT_FOUND, index=usernames.index, dtype="object")
    out.loc[first.index] = first.fillna("").values  # FILTER over a blank cell gives ""
    out[_blank(usernames)] = ""
    return out


def transform(logs: pd.DataFrame, eng: pd.DataFrame) -> pd.DataFrame:
    """Return the Coaching Logs table with columns A and B recomputed."""
    out = logs.copy()
    out["_Coaching Date"] = coaching_date(out["Coaching Date"])
    out["Client Shortcode"] = client_shortcode(out["CS Username"], out["_Coaching Date"], eng)
    return out


def check(rebuilt: pd.DataFrame, cached: pd.DataFrame) -> bool:
    """Compare the rebuilt columns with the values Excel last calculated."""
    ok = True
    for col in ["_Coaching Date", "Client Shortcode"]:
        a = rebuilt[col]
        b = cached[col]
        if col == "_Coaching Date":
            b = pd.to_datetime(b, errors="coerce")
            same = (a == b) | (a.isna() & b.isna())
        else:
            same = a.fillna("").astype(str) == b.fillna("").astype(str)
        n_bad = int((~same).sum())
        print(f"{col}: {len(a) - n_bad}/{len(a)} rows match Excel")
        if n_bad:
            ok = False
            show = ["Ticket ID", "CS Username", "Coaching Date"]
            diff = rebuilt.loc[~same, show].assign(python=a[~same], excel=b[~same])
            print(diff.head(20).to_string())
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path, help="write the rebuilt table to .csv or .xlsx")
    args = ap.parse_args()

    logs, eng = load(args.path)
    rebuilt = transform(logs, eng)
    check(rebuilt, logs)
    print(f"Not Found: {(rebuilt['Client Shortcode'] == NOT_FOUND).sum()} rows")

    if args.out:
        if args.out.suffix.lower() == ".xlsx":
            rebuilt.to_excel(args.out, index=False)
        else:
            rebuilt.to_csv(args.out, index=False)
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
