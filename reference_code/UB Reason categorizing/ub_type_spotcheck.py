"""LLM spot-check workbook for UB Type_backfill.

Reads  : <Data>/PB4108 Disengagement 2020 onwards - backfill to 2024-03.xlsx
Writes : <Data>/PB4108 UB Type_backfill - LLM spot-check.xlsx

One row per sampled ticket: the label under test, everything a judge needs to
check it (note text + non-empty form fields), Master Reason_backfill as a
reference for the human reviewer, the derivation (hidden from judges), and 3
judge slots. `confirmations` = number of judges (0-3) whose verdict is CONFIRM.

Samples are drawn in rounds. Each round takes SAMPLE rows per basis from the
tickets not drawn in earlier rounds, so round 1 is the same whatever the number
of rounds.

    uv run python ub_type_spotcheck.py build <rounds>            # refuses to overwrite
    uv run python ub_type_spotcheck.py export <judge_dir> <round> # judge inputs, 3 batches
    uv run python ub_type_spotcheck.py merge <judge_dir> "Opus 5.5" "Sonnet 5.5" "Haiku 5.5"
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

DATA = Path(r"C:\Users\Alfonso(FonsoP)Panli\OneDrive - Cloudstaff Pty Ltd\Desktop\Projects\Churn Analysis\Data")
SRC = DATA / "PB4108 Disengagement 2020 onwards - backfill to 2024-03.xlsx"
OUT = DATA / "PB4108 UB Type_backfill - LLM spot-check.xlsx"
SEEDS = {1: 20261201, 2: 20261202, 3: 20261203, 4: 20261204}
N_JUDGES = 3
VERDICTS = ["CONFIRM", "REJECT", "CANT_TELL"]

# Sample per basis and round. Riskier derivations get more rows; '-' rows (For
# Record / Deleted / no reason) are excluded because there is no UB Type to check.
SAMPLE = {
    "nearest": 100,
    "branch only": 50,
    "exact": 50,
    "form (path)": 40,
    "form (UB Type agrees)": 60,
}

FORM_COLS = [
    "Type of Voluntary Reason", "Type of Involuntary", "Type of Customer Initiated",
    "Type of Cloudstaff Initiated", "Type of Disengagement", "Type of Staff Moving between MSAs",
    "Type of End of Role", "Type of Client Deal Retracted", "Type of Business Reasons",
    "Type of CS Now Contract", "Type of Want to Hire Staff Direct", "Type of Temporary Role",
    "Type of Service Dissatisfaction", "Type of Performance Issues", "Type of Staff AWOL",
    "Type of Behavior Issues", "Type of Medical Issues", "Type of Role Being Moved",
    "Type of Attendance Issues", "Type of Fraud", "Reason for Resignation", "UB Main Reason",
    "Disengagement Category", "UB Type", "Vol/Inv", "Master Reason",
]

# Spot-check sheet layout: (column, width).
INPUTS = [("spot_id", 8), ("round", 6), ("Ticket no.", 12), ("Date Disengagement", 12),
          ("note", 60), ("form fields", 55), ("UB Type_backfill", 34)]
REFERENCE = [("Master Reason_backfill", 18)]
DERIVATION = [("UB Type_backfill_basis", 18), ("label_source", 12), ("label_evidence", 45),
              ("main_cat", 16), ("sub_cat", 20), ("detail_cat", 26)]
JUDGE = [(f"llm{j}_{k}", w) for j in range(1, N_JUDGES + 1)
         for k, w in (("model", 12), ("verdict", 11), ("suggested_ub_type", 30), ("reason", 45))]
RESULT = [("confirmations (0-3)", 12), ("rejections", 10), ("cant_tell", 10), ("judged", 8)]

JUDGE_BRIEF = """\
You are checking one label per ticket: UB Type_backfill, the most specific reason a Cloudstaff
staff disengagement happened, written as a value from the UB form tree.

For each ticket you get: the disengagement date, the free-text note (Reason for Disengagement),
the form fields that were filled in, and the label under test.

Rules used to build the label (judge against these):
1. The note's stated reason wins. Use the form fields only when the note gives no reason
   (blank, 'Voluntary'/'Involuntary' only, or no usable detail).
2. A performance exit recorded as a resignation counts as a performance reason, not resignation.
3. 'Business Reasons' (client decision not caused by staff performance, attendance, misconduct
   or health) is correct when no more specific client reason is stated.
4. The label must be one of the values on the 'UB Type options' sheet.

Verdict:
- CONFIRM   the label is a correct value for this ticket (if two values fit equally well and the
            label is one of them, CONFIRM).
- REJECT    another value on the options list fits clearly better. Give it in suggested_ub_type.
- CANT_TELL the note and form fields do not give enough to decide.

Give a one-sentence reason quoting the words you relied on. Judge each ticket on its own.
Do not look at other judges' columns.
"""


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    # Excel locks the file while it is open, so read a temp copy.
    tmp = Path(tempfile.mkdtemp()) / "backfill.xlsx"
    shutil.copy2(SRC, tmp)
    return pd.read_excel(tmp, "Backfill"), pd.read_excel(tmp, "Category definitions")


def form_text(row: pd.Series) -> str:
    parts = []
    for c in FORM_COLS:
        v = row.get(c)
        if pd.notna(v) and str(v).strip() not in ("", "-"):
            parts.append(f"{c}: {str(v).strip()}")
    return "\n".join(parts)


def note_text(row: pd.Series) -> str:
    a, b = row.get("Reason for Disengagement:"), row.get("Reason for Disengagement")
    parts = [str(x).strip() for x in (a, b) if pd.notna(x) and str(x).strip()]
    # The two columns are often identical; keep one copy.
    return "\n---\n".join(dict.fromkeys(parts))


def build_sample(d: pd.DataFrame, rounds: int) -> pd.DataFrame:
    used: set = set()
    frames = []
    for rnd in range(1, rounds + 1):
        parts = []
        for basis, n in SAMPLE.items():
            pool = d[(d["UB Type_backfill_basis"] == basis) & ~d["Ticket no."].isin(used)]
            parts.append(pool.sample(min(n, len(pool)), random_state=SEEDS[rnd]))
        s = pd.concat(parts).sample(frac=1, random_state=SEEDS[rnd])
        s.insert(0, "round", rnd)
        used |= set(s["Ticket no."])
        frames.append(s)
    s = pd.concat(frames).reset_index(drop=True)
    s.insert(0, "spot_id", [f"U{i:03d}" for i in range(1, len(s) + 1)])
    return s


def options_table(d: pd.DataFrame, cats: pd.DataFrame) -> pd.DataFrame:
    """Allowed UB Type values, with the detail_cats (and definitions) that map to each."""
    real = d[d["UB Type_backfill"] != "-"]
    g = (real.groupby("UB Type_backfill")
             .agg(tickets=("Ticket no.", "size"),
                  main_cat=("main_cat", lambda x: ", ".join(sorted(set(x)))),
                  detail_cats=("detail_cat", lambda x: ", ".join(sorted(set(x)))))
             .reset_index())
    defs = cats.set_index("detail_cat")["detail_cat definition"].to_dict()
    g["what it covers (detail_cat definitions)"] = g["detail_cats"].map(
        lambda s: " | ".join(f"{c}: {defs.get(c, '')}" for c in s.split(", ")))
    return g.sort_values(["main_cat", "UB Type_backfill"]).rename(columns={"UB Type_backfill": "UB Type"})


def write(sample: pd.DataFrame, opts: pd.DataFrame, pop: pd.Series) -> None:
    wb = Workbook()
    hdr = Font(bold=True, color="FFFFFF")
    wrap = Alignment(wrap_text=True, vertical="top")
    fills = {}
    for name, _ in INPUTS:
        fills[name] = "1F4E78"        # judge-visible inputs
    for name, _ in REFERENCE:
        fills[name] = "2E75B6"        # reference for the human, not shown to judges
    for name, _ in DERIVATION:
        fills[name] = "7F7F7F"        # derivation, not shown to judges
    for i, (name, _) in enumerate(JUDGE):
        fills[name] = ("C65911", "548235", "7030A0")[i // 4]
    for name, _ in RESULT:
        fills[name] = "000000"

    # ---- Spot-check sheet -------------------------------------------------
    ws = wb.active
    ws.title = "Spot-check"
    cols = INPUTS + REFERENCE + DERIVATION + JUDGE + RESULT
    for i, (name, w) in enumerate(cols, 1):
        c = ws.cell(1, i, name)
        c.font = hdr
        c.fill = PatternFill("solid", fgColor=fills[name])
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w

    col = {name: get_column_letter(i) for i, (name, _) in enumerate(cols, 1)}
    vcols = [col[f"llm{j}_verdict"] for j in range(1, N_JUDGES + 1)]
    copied = [n for n, _ in INPUTS + REFERENCE + DERIVATION if n not in ("note", "form fields")]

    for r in range(2, len(sample) + 2):
        src = sample.iloc[r - 2]
        values = {k: src[k] for k in copied}
        values["Date Disengagement"] = pd.to_datetime(src["Date Disengagement"]).date()
        values["note"], values["form fields"] = note_text(src), form_text(src)
        for i, (name, _) in enumerate(cols, 1):
            if name in values:
                v = values[name]
                ws.cell(r, i, None if pd.isna(v) else v).alignment = wrap
        ws[f"{col['confirmations (0-3)']}{r}"] = "=" + "+".join(f'({v}{r}="CONFIRM")' for v in vcols)
        ws[f"{col['rejections']}{r}"] = "=" + "+".join(f'({v}{r}="REJECT")' for v in vcols)
        ws[f"{col['cant_tell']}{r}"] = "=" + "+".join(f'({v}{r}="CANT_TELL")' for v in vcols)
        ws[f"{col['judged']}{r}"] = f'=COUNTA({",".join(f"{v}{r}" for v in vcols)})'

    last = len(sample) + 1
    dv = DataValidation(type="list", formula1=f'"{",".join(VERDICTS)}"', allow_blank=True)
    ws.add_data_validation(dv)
    for v in vcols:
        dv.add(f"{v}2:{v}{last}")
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
    ws.row_dimensions[1].height = 45
    # Derivation columns grouped/collapsed so a human reviewer is not anchored either.
    ws.column_dimensions.group(col[DERIVATION[0][0]], col[DERIVATION[-1][0]], hidden=True, outline_level=1)

    # ---- Summary ------------------------------------------------------------
    sm = wb.create_sheet("Summary")
    rng = lambda c: f"'Spot-check'!${c}${2}:${c}${last}"
    sc, bc, jc, rc = col["confirmations (0-3)"], col["UB Type_backfill_basis"], col["judged"], col["round"]
    rounds = sorted(sample["round"].unique())
    bold = lambda: setattr(sm[f"A{sm.max_row}"], "font", Font(bold=True))

    sm.append(["Tickets by number of LLM confirmations (fully judged rows only)"]); bold()
    sm.append(["confirmations", "all rounds", "share"] + [f"round {k}" for k in rounds])
    first = sm.max_row + 1
    for k in range(N_JUDGES + 1):
        r = sm.max_row + 1
        sm.append([k, f"=COUNTIFS({rng(sc)},{k},{rng(jc)},{N_JUDGES})",
                   f'=IFERROR(B{r}/SUM($B${first}:$B${first + N_JUDGES}),"")']
                  + [f"=COUNTIFS({rng(sc)},{k},{rng(jc)},{N_JUDGES},{rng(rc)},{rd})" for rd in rounds])
    end = sm.max_row
    sm.append(["total", f"=SUM(B{first}:B{end})", ""]
              + [f"=SUM({get_column_letter(4 + i)}{first}:{get_column_letter(4 + i)}{end})" for i in range(len(rounds))])
    sm.append([])
    sm.append([f"By UB Type_backfill_basis, all rounds (sample is stratified; 'weighted' rescales to all "
               f"{int(sum(pop.get(b, 0) for b in SAMPLE)):,} labelled tickets)"]); bold()
    sm.append(["basis", "tickets in file", "sampled", "judged", "0", "1", "2", "3",
               "majority confirmed (>=2)", "share >=2"])
    top = sm.max_row + 1
    for basis in SAMPLE:
        r = sm.max_row + 1
        cnt = lambda k: f'=COUNTIFS({rng(bc)},$A{r},{rng(sc)},{k},{rng(jc)},{N_JUDGES})'
        sm.append([basis, int(pop.get(basis, 0)), f"=COUNTIF({rng(bc)},$A{r})",
                   f"=COUNTIFS({rng(bc)},$A{r},{rng(jc)},{N_JUDGES})",
                   cnt(0), cnt(1), cnt(2), cnt(3), f"=G{r}+H{r}", f'=IFERROR(I{r}/D{r},"")'])
    bot = sm.max_row
    sm.append(["weighted overall share >=2", "", "", "", "", "", "", "", "",
               f'=IFERROR(SUMPRODUCT(B{top}:B{bot},J{top}:J{bot})/SUMPRODUCT(B{top}:B{bot},--(D{top}:D{bot}>0)),"")'])
    for c, w in zip("ABCDEFGHIJ", (28, 14, 9, 9, 9, 9, 6, 6, 14, 10)):
        sm.column_dimensions[c].width = w

    # ---- Options / brief / about --------------------------------------------
    op = wb.create_sheet("UB Type options")
    op.append(list(opts.columns))
    for r in opts.itertuples(index=False):
        op.append(list(r))
    for c, w in zip("ABCDE", (40, 8, 22, 40, 120)):
        op.column_dimensions[c].width = w
    for c in op[1]:
        c.font = Font(bold=True)

    jb = wb.create_sheet("Judge brief")
    jb.column_dimensions["A"].width = 110
    for line in JUDGE_BRIEF.splitlines():
        jb.append([line])

    ab = wb.create_sheet("About")
    ab.column_dimensions["A"].width = 28
    ab.column_dimensions["B"].width = 110
    per_round = ", ".join(f"{k} {v}" for k, v in SAMPLE.items())
    for row in [
        ("Source", SRC.name + " (sheet Backfill)"),
        ("Sample", f"{len(sample)} tickets in {len(rounds)} round(s). Each round: {per_round}, drawn at random "
                   f"(seeds {', '.join(str(SEEDS[k]) for k in rounds)}) from tickets not in an earlier round. "
                   "'-' rows (For Record / Deleted / no reason) are excluded."),
        ("Dark blue columns", "What each judge sees: note, form fields (non-empty only, incl. the sheet's own UB Type), label."),
        ("Master Reason_backfill", "Reference for the reviewer only. NOT shown to judges and not checked."),
        ("Grey columns (collapsed)", "How the label was derived. NOT shown to judges, used afterwards to explain misses."),
        ("Judge columns", "One block per LLM: model, verdict (CONFIRM / REJECT / CANT_TELL), suggested_ub_type if REJECT, reason."),
        ("confirmations (0-3)", "Number of judges whose verdict is CONFIRM. 'judged' = how many verdicts are filled in."),
        ("Independence", "Each judge runs in a fresh context with only the Judge brief, the options sheet and the dark blue columns."),
    ]:
        ab.append(row)
    for r in ab.iter_rows():
        for c in r:
            c.alignment = Alignment(wrap_text=True, vertical="top")

    wb.save(OUT)


def build(rounds: int) -> None:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} exists; move it away first (it may hold judge verdicts).")
    d, cats = load()
    sample = build_sample(d, rounds)
    write(sample, options_table(d, cats), d["UB Type_backfill_basis"].value_counts())
    print(f"wrote {OUT}  ({len(sample)} rows)")
    print(sample.groupby(["round", "UB Type_backfill_basis"]).size().to_string())


def export(judge_dir: Path, rnd: int, batches: int = 3) -> None:
    """Judge inputs for one round: brief, options and the judge-visible columns only."""
    wb = load_workbook(OUT, read_only=True)
    ws = wb["Spot-check"]
    rows = list(ws.iter_rows(values_only=True))
    h = rows[0]
    tickets = []
    for r in rows[1:]:
        d = dict(zip(h, r))
        if d["round"] == rnd:
            tickets.append({"spot_id": d["spot_id"], "date": str(d["Date Disengagement"])[:10],
                            "note": d["note"] or "", "form_fields": d["form fields"] or "",
                            "label_under_test": d["UB Type_backfill"]})
    opts = [{"ub_type": r[0], "covers": r[4]} for r in wb["UB Type options"].iter_rows(min_row=2, values_only=True)]
    judge_dir.mkdir(parents=True, exist_ok=True)
    (judge_dir / "options.json").write_text(json.dumps(opts, indent=1, ensure_ascii=False), encoding="utf-8")
    (judge_dir / "brief.txt").write_text(JUDGE_BRIEF, encoding="utf-8")
    size = -(-len(tickets) // batches)
    for b in range(batches):
        chunk = tickets[b * size:(b + 1) * size]
        (judge_dir / f"tickets_b{b + 1}.json").write_text(json.dumps(chunk, indent=1, ensure_ascii=False), encoding="utf-8")
        for j in range(1, N_JUDGES + 1):
            (judge_dir / f"llm{j}_b{b + 1}").mkdir(exist_ok=True)
    print(f"round {rnd}: {len(tickets)} tickets in {batches} batches -> {judge_dir}")


def merge(judge_dir: Path, models: dict[int, str]) -> None:
    """Validate <judge_dir>/llm<j>_b<b>/responses.json and write them into the judge slots."""
    options = {o["ub_type"] for o in json.loads((judge_dir / "options.json").read_text(encoding="utf-8"))}
    expected = set()
    for f in judge_dir.glob("tickets_b*.json"):
        expected |= {t["spot_id"] for t in json.loads(f.read_text(encoding="utf-8"))}
    wb = load_workbook(OUT)
    ws = wb["Spot-check"]
    h = {c.value: c.column for c in ws[1]}
    row_of = {ws.cell(r, 1).value: r for r in range(2, ws.max_row + 1)}
    assert expected <= set(row_of), "judge inputs contain spot_ids that are not in the sheet"
    for j, model in models.items():
        resp = []
        for f in sorted(judge_dir.glob(f"llm{j}_b*/responses.json")):
            resp += json.loads(f.read_text(encoding="utf-8"))
        ids = [x["spot_id"] for x in resp]
        assert len(ids) == len(set(ids)) and set(ids) == expected, \
            f"llm{j}: {len(ids)} responses do not match the {len(expected)} exported tickets"
        for x in resp:
            v, s = x["verdict"], (x.get("suggested_ub_type") or "").strip()
            assert v in VERDICTS, f"llm{j} {x['spot_id']}: bad verdict {v!r}"
            assert v != "REJECT" or s in options, f"llm{j} {x['spot_id']}: suggested {s!r} not an option"
            r = row_of[x["spot_id"]]
            ws.cell(r, h[f"llm{j}_model"], model)
            ws.cell(r, h[f"llm{j}_verdict"], v)
            ws.cell(r, h[f"llm{j}_suggested_ub_type"], s or None)
            ws.cell(r, h[f"llm{j}_reason"], x.get("reason", "")).alignment = Alignment(wrap_text=True, vertical="top")
        print(f"llm{j} ({model}): {len(resp)} verdicts merged")
    wb.save(OUT)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        build(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    elif cmd == "export":
        export(Path(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "merge":
        merge(Path(sys.argv[2]), {i + 1: m for i, m in enumerate(sys.argv[3:3 + N_JUDGES])})
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
