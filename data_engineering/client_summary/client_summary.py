"""Rebuild the calculated columns of `Client Summary.xlsx` in Python.

"Client Summary" has one row per client per month (A:D pasted: Client Name,
Shortcode, Region, Report Month) and seven formula columns. They count
engagements on the "Engagement List 11152026" tab (pasted export) through
three named ranges: RawShortcode = K, RawEngDate = M, RawDisDate = N.

    E  Added                COUNTIFS(shortcode = B, Engagement Date in the month)
    F  Removed              COUNTIFS(shortcode = B, Disengagement Date in the month)
    G  Net                  =E-F
    H  Current Staff Count  engagements with Engagement Date <= month end and
                            (Disengagement Date > month end or blank)
    I  Monthly Segment      size band of H (see SEGMENTS)
    J  Current Segment      =IF(B2=B3,J3,I2)   -> I of the client's LAST row
                            (copied up through the block of same-shortcode rows)
    K  Peak Segment         =IF(B2=B1,K1, band(MAXIFS(H2:H201,B2:B201,B2)))
                            -> on a client's first row: band of the highest H
                            among that row and the next 199 rows with the same
                            shortcode; later rows copy it down

"The month" is EOMONTH(D,-1)+1 .. EOMONTH(D,0), both ends inclusive.

Excel-specific behaviour kept on purpose:
  * COUNTIFS / MAXIFS / "=" match text case-insensitively, and * ? ~ in a
    shortcode act as wildcards;
  * date criteria only count cells that hold a date or number (text is skipped);
    a blank Disengagement Date (empty or "") means still engaged;
  * Peak Segment looks only 200 rows ahead (the formula's window), and J/K
    depend on the sheet's row order.

Usage:
    python client_summary.py                 # rebuild + check against Excel's cached values
    python client_summary.py --out out.csv   # also write the rebuilt table
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "Client Summary.xlsx"
SHEET = "Client Summary"
ENG_SHEET = "Engagement List 11152026"
PEAK_WINDOW = 200  # MAXIFS(H2:H201, ...) -> this row + the next 199
SEGMENTS = [  # (test, label), first true wins
    (lambda n: n > 500, "9. Limpopo (501+)"),
    (lambda n: n >= 200, "8. Ruaha (200 to 500)"),
    (lambda n: n >= 100, "7. Yellowstone (100 to 199)"),
    (lambda n: n >= 60, "6. Serengeti (60 to 99)"),
    (lambda n: n >= 30, "5. Kruger (30-59)"),
    (lambda n: n >= 10, "4. Kakadu (10-29)"),
    (lambda n: n >= 5, "3. Yosemite (5-9)"),
    (lambda n: n >= 2, "2. Genesis (2-4)"),
    (lambda n: n == 1, "1. Spark (1)"),
]
BONEYARD = "0. Boneyard or AirBridge"


def segment(n) -> str:
    for test, label in SEGMENTS:
        if test(n):
            return label
    return BONEYARD


def _date_serial(v) -> float:
    """Serial for date criteria; NaN when COUNTIFS would skip the cell (blank/text)."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return np.nan
    if isinstance(v, (int, float)):
        return float(v)
    return _xl.to_serial(v)


def _criteria_matcher(keys: np.ndarray):
    """Return f(criterion) -> boolean mask over keys, with Excel wildcard rules."""
    by_key: dict[str, np.ndarray] = {}
    for i, k in enumerate(keys):
        by_key.setdefault(k, []).append(i)
    by_key = {k: np.array(v) for k, v in by_key.items()}

    def match(crit: str) -> np.ndarray:
        if crit == "":  # criterion pointing at an empty cell -> treated as 0, no text match
            return np.array([], dtype=int)
        if not re.search(r"[*?~]", crit):
            return by_key.get(crit, np.array([], dtype=int))
        rx = "".join(
            ".*" if c == "*" else "." if c == "?" else re.escape(c)
            for c in re.sub(r"~([*?~])", lambda m: "\0" + m.group(1), crit)
        ).replace("\\\0", "")
        hit = [i for k, ix in by_key.items() if re.fullmatch(rx, k, re.S) for i in ix]
        return np.array(sorted(hit), dtype=int)

    return match


def transform(sheet: _xl.Sheet, eng: _xl.Sheet) -> dict[str, pd.Series]:
    v = sheet.values
    keys = v["B"].map(lambda x: _xl.excel_text(x).casefold())
    first = v["D"].map(_xl.month_start)
    ms = first.map(lambda d: _xl.to_serial(d) if d is not None else np.nan).to_numpy(float)
    me = first.map(
        lambda d: _xl.to_serial(d + pd.offsets.MonthEnd(0)) if d is not None else np.nan
    ).to_numpy(float)

    ev = eng.values
    e_key = ev["K"].map(lambda x: _xl.excel_text(x).casefold()).to_numpy(object)
    e_eng = ev["M"].map(_date_serial).to_numpy(float)
    e_dis = ev["N"].map(_date_serial).to_numpy(float)
    e_open = ev["N"].map(_xl.is_blank).to_numpy(bool)
    match = _criteria_matcher(e_key)

    added = np.zeros(len(v), int)
    removed = np.zeros(len(v), int)
    count = np.zeros(len(v), int)
    for key, pos in pd.Series(np.arange(len(v))).groupby(keys.to_numpy()).groups.items():
        ix = match(key)
        if len(ix) == 0:
            continue
        pos = np.asarray(pos)
        lo, hi = ms[pos][:, None], me[pos][:, None]
        en, di, op = e_eng[ix][None, :], e_dis[ix][None, :], e_open[ix][None, :]
        added[pos] = ((en >= lo) & (en <= hi)).sum(1)
        removed[pos] = ((di >= lo) & (di <= hi)).sum(1)
        count[pos] = ((en <= hi) & ((di > hi) | op)).sum(1)

    idx = v.index
    monthly = [segment(n) for n in count]

    # J: walk upwards, copying the next row's value while the shortcode repeats
    b = v["B"].tolist() + [None]
    current = [None] * len(v)
    for r in range(len(v) - 1, -1, -1):
        same_as_next = r + 1 < len(v) and _xl.excel_eq(b[r], b[r + 1])
        current[r] = current[r + 1] if same_as_next else monthly[r]
    # K: walk downwards; first row of a block takes the band of MAXIFS over a 200-row window
    above = [sheet.header.get("B")] + b[:-1]
    peak = [None] * len(v)
    for r in range(len(v)):
        if _xl.excel_eq(b[r], above[r]) and r > 0:
            peak[r] = peak[r - 1]
            continue
        window = range(r, min(r + PEAK_WINDOW, len(v)))
        crit = keys.iat[r]
        hits = [count[w] for w in window if crit != "" and _wild_eq(keys.iat[w], crit)]
        peak[r] = segment(max(hits) if hits else 0)

    return {
        "E": pd.Series(added, index=idx),
        "F": pd.Series(removed, index=idx),
        "G": pd.Series(added - removed, index=idx),
        "H": pd.Series(count, index=idx),
        "I": pd.Series(monthly, index=idx),
        "J": pd.Series(current, index=idx),
        "K": pd.Series(peak, index=idx),
    }


def _wild_eq(value: str, crit: str) -> bool:
    if not re.search(r"[*?~]", crit):
        return value == crit
    return bool(_criteria_matcher(np.array([value], dtype=object))(crit).size)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    sheet = _xl.read_sheet(args.path, SHEET)
    eng = _xl.read_sheet(args.path, ENG_SHEET)
    rebuilt = transform(sheet, eng)
    _xl.check(args.path.name, sheet, SHEET, rebuilt, show=["B", "D"])
    if args.out:
        _xl.write_out({SHEET: _xl.to_table(sheet, rebuilt)}, args.out)


if __name__ == "__main__":
    main()
