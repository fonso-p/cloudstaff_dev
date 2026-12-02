"""Shared helpers for the workbook rebuild scripts in data_engineering/.

Each rebuild script recomputes a workbook's formula columns in pandas and
checks the result against the values Excel last calculated (the cached values
stored in the file). The helpers here:

  * read_sheet: load one sheet twice, as cached values and as formulas, into
    DataFrames whose columns are Excel letters (A, B, ...) and whose index is
    the Excel row number, so formulas can be ported cell for cell;
  * excel_* functions: small ports of Excel behaviour that pandas does not
    copy by default (case-insensitive "=", TRIM, number coercion, ...);
  * check: compare rebuilt vs cached on the rows where a column really holds a
    formula, and print a one-line summary per column.

Scripts import this module with `sys.path.insert(0, <data_engineering>)`.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter

DATA_DIR = Path(
    r"C:\Users\Alfonso(FonsoP)Panli\OneDrive - Cloudstaff Pty Ltd\Desktop"
    r"\Projects\Churn Analysis\Data Engineering"
)
EXCEL_EPOCH = dt.datetime(1899, 12, 30)


# --------------------------------------------------------------------------- reading


@dataclass
class Sheet:
    values: pd.DataFrame  # cached values, columns = letters, index = Excel row
    formulas: pd.DataFrame  # formula text where the cell is a formula, else None
    header: dict[str, object] = field(default_factory=dict)  # letter -> row-1 value

    def is_formula(self, col: str) -> pd.Series:
        return self.formulas[col].notna()

    def letter(self, header_name: str, nth: int = 0) -> str:
        """Column letter of the nth column whose header equals header_name."""
        hits = [k for k, v in self.header.items() if v == header_name]
        return hits[nth]


def _rows(ws, ncols: int) -> list[list]:
    out = []
    for row in ws.iter_rows(min_row=2, max_col=ncols, values_only=True):
        row = list(row) + [None] * (ncols - len(row))
        out.append(row)
    return out


def read_sheet(path: Path, sheet: str) -> Sheet:
    """Load a sheet as cached values and as formula text, aligned by cell."""
    wb_v = openpyxl.load_workbook(path, read_only=True, data_only=True)
    wb_f = openpyxl.load_workbook(path, read_only=True)
    ws_v, ws_f = wb_v[sheet], wb_f[sheet]
    header_row = next(ws_v.iter_rows(min_row=1, max_row=1, values_only=True))
    ncols = len(header_row)
    letters = [get_column_letter(i + 1) for i in range(ncols)]

    vals = _rows(ws_v, ncols)
    forms = []
    for row in _rows(ws_f, ncols):
        forms.append(
            [
                (getattr(v, "text", v) if isinstance(getattr(v, "text", v), str)
                 and str(getattr(v, "text", v)).startswith("=") else None)
                for v in row
            ]
        )
    # drop trailing fully-empty rows
    while vals and all(v is None for v in vals[-1]) and all(f is None for f in forms[-1]):
        vals.pop()
        forms.pop()
    index = pd.RangeIndex(2, 2 + len(vals), name="row")
    wb_v.close()
    wb_f.close()
    return Sheet(
        values=pd.DataFrame(vals, columns=letters, index=index, dtype=object),
        formulas=pd.DataFrame(forms, columns=letters, index=index, dtype=object),
        header=dict(zip(letters, header_row)),
    )


# --------------------------------------------------------------------------- Excel semantics


def is_blank(v) -> bool:
    """True where Excel treats the cell as "" (empty cell or empty text)."""
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and v == "")


def excel_eq(a, b) -> bool:
    """Excel "=": text compares case-insensitively, a blank cell equals "" and 0."""
    if is_blank(a) and is_blank(b):
        return True
    if is_blank(a):
        a = "" if isinstance(b, str) else 0
    if is_blank(b):
        b = "" if isinstance(a, str) else 0
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    if isinstance(a, str) or isinstance(b, str):
        return False  # text never equals a number in "="
    return a == b


def excel_number(v):
    """Excel arithmetic coercion: blank -> 0, numeric text -> number, else None (#VALUE!)."""
    if is_blank(v):
        return 0.0
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, (dt.datetime, pd.Timestamp)):
        return to_serial(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def excel_trim(v) -> str:
    """Excel TRIM: strip spaces at both ends and collapse inner runs of spaces."""
    return re.sub(" +", " ", str(v).strip(" ")) if not is_blank(v) else ""


def excel_text(v) -> str:
    """How Excel turns a value into text for SEARCH/LEFT/& (blank -> "")."""
    if is_blank(v):
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def ref_value(v):
    """What a formula returns when it points at a cell: an empty cell shows as 0."""
    return 0 if v is None else v


def to_serial(v) -> float:
    return (pd.Timestamp(v) - pd.Timestamp(EXCEL_EPOCH)) / pd.Timedelta(days=1)


def month_start(v):
    """EOMONTH(v,-1)+1 for one value; None if v is not a date."""
    if isinstance(v, (int, float)) and not isinstance(v, bool) and not is_blank(v):
        v = EXCEL_EPOCH + dt.timedelta(days=float(v))
    if isinstance(v, (dt.datetime, dt.date, pd.Timestamp)):
        ts = pd.Timestamp(v)
        return pd.Timestamp(ts.year, ts.month, 1)
    return None


# --------------------------------------------------------------------------- output


def to_table(sheet: Sheet, rebuilt: dict[str, pd.Series]) -> pd.DataFrame:
    """The sheet with rebuilt values on formula rows, headed by the sheet's headers."""
    out = sheet.values.copy()
    for col, series in rebuilt.items():
        mask = sheet.is_formula(col)
        out.loc[mask, col] = series[mask]
    out.columns = [f"{c} {sheet.header.get(c)}" if sheet.header.get(c) is not None else c for c in out.columns]
    return out


def write_out(tables: dict[str, pd.DataFrame], out: Path) -> None:
    """Write one or more rebuilt sheets to .xlsx (one tab each) or .csv (first only)."""
    if out.suffix.lower() == ".xlsx":
        with pd.ExcelWriter(out) as xw:
            for name, df in tables.items():
                df.to_excel(xw, sheet_name=name[:31], index=False)
    else:
        next(iter(tables.values())).to_csv(out, index=False)
    print(f"wrote {out}")


# --------------------------------------------------------------------------- checking


def norm(v) -> str:
    """Comparable text for a cell value (dates as Excel serials, 1.0 -> '1')."""
    if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NaT:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (dt.datetime, dt.date, pd.Timestamp)):
        v = to_serial(v)
    if isinstance(v, (int, float)):
        v = round(float(v), 6)
        return str(int(v)) if v.is_integer() else repr(v)
    return str(v)


@dataclass
class Result:
    workbook: str
    sheet: str
    column: str
    formula_rows: int
    matched: int

    @property
    def ok(self) -> bool:
        return self.formula_rows == self.matched


def check(
    workbook: str,
    sheet: Sheet,
    sheet_name: str,
    rebuilt: dict[str, pd.Series],
    show: list[str] | None = None,
) -> list[Result]:
    """Compare rebuilt columns with cached values on that column's formula rows."""
    results = []
    for col, series in rebuilt.items():
        mask = sheet.is_formula(col)
        a = series[mask].map(norm)
        b = sheet.values.loc[mask, col].map(norm)
        same = a == b
        res = Result(workbook, sheet_name, f"{col} {sheet.header.get(col)!s}"[:60], int(mask.sum()), int(same.sum()))
        results.append(res)
        flag = "OK " if res.ok else "!! "
        print(f"{flag}{sheet_name} | {res.column}: {res.matched}/{res.formula_rows} formula rows match Excel")
        if not res.ok:
            bad = same[~same].index[:10]
            cols = show or []
            print(
                pd.DataFrame(
                    {**{c: sheet.values.loc[bad, c] for c in cols}, "python": a[bad], "excel": b[bad]}
                ).to_string()
            )
    return results
