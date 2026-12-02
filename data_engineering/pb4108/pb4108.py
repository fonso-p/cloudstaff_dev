"""Rebuild the calculated columns of `PB4108 Disengagement 2020 onwards.xlsx`.

Tab "PB 4108" is the UB disengagement ticket export (K:CP) with derived
columns in A:J. Most of the 14,845 rows are pasted values; formulas remain
on 2,550 rows (18..14814), and H/I/J use different formula versions on
different rows. The script ports each version and applies it only to the rows
where the workbook uses it (detected from the formula text), so the check is
cell for cell. The "Mapping" tab in the workbook documents the same logic.

Reference tab ranges used: A:C client list (shortcode, name, region),
E:F sub-reason -> main reason, V:W account-code aliases, Y:Z keyword -> main reason.

  A  Year Disengagement   =IFERROR(YEAR(C),"-")                         34 rows
  B  Month Disengagement  =IFERROR(EOMONTH(C,-1)+1,"-")                 34 rows
  C  Date Disengagement   =IF(BL=0,"-",BL)       BL = Desired Last Day  34 rows
  D  Client Region        XLOOKUP(E, Ref A -> Ref C, else "Internal" if CS Division (AB) = "Hub" else FALSE)
  E  Client ShortCode     from Account Name (AA): text in "(...)" up to ")" or "-",
                          via the V:W alias list, matched to Ref A; else AA matched to
                          Ref A, then to Ref B (client name); else the "(...)" code or
                          "Not in Reference". Test tickets -> "-".
  F  Client Name          XLOOKUP(E, Ref A -> Ref B, else AA)
  G  Vol/Inv              =AQ (Reason for Disengagement)
  H  UB Main Reason       v1 (older tickets): Attendance / Performance / Medical from the
                             AWOL (BE), Behavior (BF), Fraud (BJ), Medical (BG) columns,
                             else the first Reference keyword (Y) found in Disengagement
                             Category (AN), then in the free-text reason (S).
                          v2: =AL (Reason for NO Replacement)
                          v3 (form era): Voluntary -> Resignation; Involuntary -> the
                             Customer/Cloudstaff-initiated sub-reason (AT/AU) looked up in
                             Ref E:F; anything else "Defaulted".
  I  UB Type              v1: first filled BE/BF/BJ/BG, else AN (or S when AN is blank/NA/
                             Other), first 120 characters.
                          v3: drills through the "Type of ..." columns AV:BJ, up to two
                             levels ("Level 1 - Level 2").
  J  Master Reason        v1 and v3: Service Dissatisfaction / Performance / Attendance
                             -> "Business Reason" if Future Re-Hire (AO) contains "Yes",
                             else "Service Dissatisfaction"; v3 adds pass-throughs for
                             For Record / Deleted / Voluntary and a fallback for "Defaulted".

Not rebuilt (linked, not calculated): K:CP on rows 14781..14814 and Reference
A2:C2 are `=[1]Sheet1!..` / `=[2]MyStaff!..` pulls from other workbooks that
are not in this folder; Reference T2 is a one-cell scratch check.

Usage:
    python pb4108.py                  # rebuild + check against Excel's cached values
    python pb4108.py --out out.xlsx   # also write the rebuilt tab
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _xl  # noqa: E402
from _xl import excel_eq as eq, excel_text as text, is_blank, ref_value  # noqa: E402

WORKBOOK = _xl.DATA_DIR / "PB4108 Disengagement 2020 onwards.xlsx"
SHEET = "PB 4108"
REF_SHEET = "Reference"
TEST_TICKET = "THIS IS A TEST ONLY PLEASE IGNORE."
PEOPLE = ("Service Dissatisfaction", "Performance", "Attendance")
J_SD_LIST = ("Service Dissatisfaction", "Fraud", "Staff AWOL Issues", "Behavior Issues",
             "Performance Issues", "Attendance Issues")
J_BR_LIST = ("Business Reasons", "End of Role", "Client Pullout",
             "Client Contract Cancellation (All Staff Disengaged) - Client Pull-out",
             "Want to Hire Staff Direct", "Medical Issues")


# --------------------------------------------------------------------------- Reference tab


class Ref:
    """The Reference tab's lookup ranges, with Excel's first-match, case-insensitive rules."""

    def __init__(self, ref: _xl.Sheet):
        v = ref.values

        def rng(col, last):
            return [v.at[r, col] if r in v.index else None for r in range(2, last + 1)]

        self.codes = rng("A", 5000)
        self.names = rng("B", 5000)
        self.regions = rng("C", 5000)
        self.sub = rng("E", 500)
        self.main = rng("F", 500)
        self.alias_from = rng("V", 200)
        self.alias_to = rng("W", 200)
        kw, mr = rng("Y", 300), rng("Z", 300)
        self.keywords = [(text(k).casefold(), m) for k, m in zip(kw, mr) if not is_blank(k)]
        self._code_ix = self._index(self.codes)
        self._name_ix = self._index(self.names)
        self._alias_ix = self._index(self.alias_from)
        self._sub_ix = self._index(self.sub)

    @staticmethod
    def _index(values: list) -> dict[str, int]:
        ix: dict[str, int] = {}
        for i, x in enumerate(values):
            if not is_blank(x):
                ix.setdefault(text(x).casefold(), i)
        return ix

    @staticmethod
    def match(ix: dict[str, int], x):
        return None if is_blank(x) else ix.get(text(x).casefold())

    def keyword_reason(self, t) -> str | object:
        """First Ref Z whose Ref Y keyword appears in t (SEARCH: case-insensitive)."""
        s = text(t).casefold()
        for k, m in self.keywords:
            if k in s:
                return ref_value(m)
        return ""


# --------------------------------------------------------------------------- columns


def ok(x) -> bool:
    return not is_blank(x) and not eq(x, "NA")


def col_C(r):
    bl = r["BL"]
    return "-" if eq(bl, 0) and not isinstance(bl, str) or bl is None else bl


def _as_date(c):
    if isinstance(c, str):
        if c == "":
            return None
        d = pd.to_datetime(c, errors="coerce")
        return None if pd.isna(d) else d
    if isinstance(c, bool) or c is None:
        return None
    if isinstance(c, (int, float)):
        return _xl.EXCEL_EPOCH + pd.Timedelta(days=float(c))
    return pd.Timestamp(c)


def col_A(c):
    d = _as_date(c)
    return "-" if d is None else d.year


def col_B(c):
    d = _as_date(c)
    return "-" if d is None else _xl.month_start(d)


def col_E(r, ref: Ref):
    a = _xl.excel_trim(r["AA"])
    if a == "":
        return ""
    if eq(a, TEST_TICKET):
        return "-"
    o = a.find("(") + 1  # FIND: case-sensitive, 1-based, 0 if absent
    mid = a[o:o + 999]
    cut = [p for p in (mid.find(")"), mid.find("-")) if p >= 0]
    raw = _xl.excel_trim(mid[: min(cut)] if cut else mid)
    hit = ref.match(ref._alias_ix, raw)
    c = ref_value(ref.alias_to[hit]) if hit is not None else raw
    for ix, key in ((ref._code_ix, c), (ref._code_ix, a), (ref._name_ix, a)):
        hit = ref.match(ix, key)
        if hit is not None:
            return ref_value(ref.codes[hit])
    return c if o else "Not in Reference"


def col_D(r, e, ref: Ref):
    hit = ref.match(ref._code_ix, e)
    if hit is not None:
        return ref_value(ref.regions[hit])
    return "Internal" if eq(r["AB"], "Hub") else False


def col_F(r, e, ref: Ref):
    hit = ref.match(ref._code_ix, e)
    return ref_value(ref.names[hit]) if hit is not None else ref_value(r["AA"])


def col_H_v1(r, ref: Ref):
    if ok(r["BE"]):
        return "Attendance"
    if ok(r["BF"]) or ok(r["BJ"]):
        return "Performance"
    if ok(r["BG"]):
        return "Medical"
    a = ref.keyword_reason(r["AN"])
    return a if not eq(a, "") else ref.keyword_reason(r["S"])


def col_H_v3(r, ref: Ref):
    if eq(r["AQ"], "Voluntary"):
        return "Resignation"
    key = None
    if eq(r["AQ"], "Involuntary"):
        if eq(r["AS"], "Customer Initiated"):
            key = r["AT"]
        elif eq(r["AS"], "Cloudstaff Initiated"):
            key = r["AU"]
    hit = ref.match(ref._sub_ix, key)
    return ref_value(ref.main[hit]) if hit is not None else "Defaulted"


def col_I_v1(r, h):
    if eq(h, ""):
        return "-"
    for c in ("BE", "BF", "BJ", "BG"):
        if ok(r[c]):
            return r[c]
    src = r["S"] if (is_blank(r["AN"]) or eq(r["AN"], "NA") or eq(r["AN"], "Other")) else r["AN"]
    return _xl.excel_trim(text(src)[:120])


def col_I_v3(r, type_cols: dict[str, str]):
    """type_cols: casefolded header ('type of ...') -> column letter, for AV:BJ."""
    base = None
    if eq(r["AQ"], "Voluntary"):
        base = r["AR"]
    elif eq(r["AQ"], "Involuntary"):
        if eq(r["AS"], "Customer Initiated"):
            base = r["AT"]
        elif eq(r["AS"], "Cloudstaff Initiated"):
            base = r["AU"]
    if base is None or is_blank(base) or eq(base, "NA"):
        return "-"

    def nx(x):
        if is_blank(x) or eq(x, "NA"):
            return ""
        col = type_cols.get(("Type of " + text(x)).casefold()) or type_cols.get(
            ("Type of " + text(x).replace(" Issues", "")).casefold()
        )
        v = r[col] if col else None
        return "" if is_blank(v) or eq(v, "NA") else v

    b = nx(base)
    if eq(b, ""):
        return base
    c = nx(b)
    return text(b) + ("" if eq(c, "") else " - " + text(c))


def _sd(r):
    return "Business Reason" if "yes" in text(r["AO"]).casefold() else "Service Dissatisfaction"


def col_J_v1(r, h):
    if eq(h, ""):
        return ""
    if any(eq(h, x) for x in PEOPLE):
        return _sd(r)
    if eq(h, "Resignation") or eq(h, "For Record Purpose Only"):
        return h
    return "Business Reason"


def col_J_v3(r, h, i):
    aq = r["AQ"]
    if eq(aq, "For Record Purpose Only"):
        return aq
    if eq(aq, "Deleted"):
        return "Deleted"
    if eq(aq, "Voluntary"):
        return "Resignation"
    if not eq(aq, "Involuntary"):
        return ""
    sd = _sd(r)
    if any(eq(h, x) for x in PEOPLE):
        return sd
    if not eq(h, "Defaulted"):
        return "Business Reason"
    if not eq(i, "-"):
        return sd if "failed 3rd" in text(i).casefold() else "Business Reason"

    def cat(x):
        if any(eq(x, y) for y in J_SD_LIST):
            return sd
        if any(eq(x, y) for y in J_BR_LIST):
            return "Business Reason"
        return ""

    for c in ("AS", "AT", "AU"):
        out = cat(r[c])
        if out != "":
            return out
    return ""


# --------------------------------------------------------------------------- driver


def _version(formula: str | None, col: str) -> str | None:
    if formula is None:
        return None
    if col == "H":
        return "v1" if "LAMBDA" in formula else "v2" if formula.startswith("=AL") else "v3"
    if col == "I":
        return "v3" if "_xlpm.base" in formula else "v1"
    if col == "J":
        return "v3" if "_xlpm.r,$AQ" in formula else "v1"
    return "v1"


def transform(sheet: _xl.Sheet, ref: Ref) -> dict[str, pd.Series]:
    v, f = sheet.values, sheet.formulas
    type_cols = {
        str(sheet.header[c]).casefold(): c
        for c in sheet.header
        if c in _letters("AV", "BJ") and sheet.header[c] is not None
    }
    out = {c: pd.Series(None, index=v.index, dtype=object) for c in "ABCDEFGHIJ"}

    def cur(col, row):  # the cell as the workbook sees it: rebuilt if formula, else pasted
        return out[col].at[row] if f.at[row, col] is not None else v.at[row, col]

    for row, r in v.iterrows():
        if f.at[row, "C"] is not None:
            out["C"].at[row] = col_C(r)
        c = cur("C", row)
        out["A"].at[row] = col_A(c)
        out["B"].at[row] = col_B(c)
        out["E"].at[row] = col_E(r, ref)
        e = cur("E", row)
        out["D"].at[row] = col_D(r, e, ref)
        out["F"].at[row] = col_F(r, e, ref)
        out["G"].at[row] = ref_value(r["AQ"])

        hv = _version(f.at[row, "H"], "H")
        if hv:
            out["H"].at[row] = {"v1": lambda: col_H_v1(r, ref), "v2": lambda: ref_value(r["AL"]),
                                "v3": lambda: col_H_v3(r, ref)}[hv]()
        h = cur("H", row)
        iv = _version(f.at[row, "I"], "I")
        if iv:
            out["I"].at[row] = col_I_v3(r, type_cols) if iv == "v3" else col_I_v1(r, h)
        i = cur("I", row)
        jv = _version(f.at[row, "J"], "J")
        if jv:
            out["J"].at[row] = col_J_v3(r, h, i) if jv == "v3" else col_J_v1(r, h)
    return out


def _letters(first: str, last: str) -> list[str]:
    from openpyxl.utils import column_index_from_string as ci, get_column_letter as gl
    return [gl(i) for i in range(ci(first), ci(last) + 1)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--path", type=Path, default=WORKBOOK)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    sheet = _xl.read_sheet(args.path, SHEET)
    ref = Ref(_xl.read_sheet(args.path, REF_SHEET))
    rebuilt = transform(sheet, ref)
    _xl.check(args.path.name, sheet, SHEET, rebuilt, show=["K", "AA", "AQ", "AN"])
    if args.out:
        _xl.write_out({SHEET: _xl.to_table(sheet, rebuilt)}, args.out)


if __name__ == "__main__":
    main()
