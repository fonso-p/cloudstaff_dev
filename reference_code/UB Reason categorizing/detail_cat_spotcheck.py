"""LLM spot-check workbook for detail_cat (the 3rd level of the UB reason categorization).

Reads  : <Data>/PB4108 Disengagement 2020 onwards - backfill to 2024-03.xlsx
Writes : <Data>/PB4108 detail_cat - LLM spot-check.xlsx

UB Type_backfill is a routing of detail_cat into the form's (more generic) values;
the user accepts that routing, so this checks detail_cat itself.

Sample: 600 tickets not in the UB Type spot-check, 300 whose label came from the note
and 300 from the form fields, each split across main_cat in proportion with a floor
of 10 per cell. The 7 rule tickets (test / cancelled) are not sampled. Results are
weighted back to the population by (source, main_cat) cell.

    uv run python detail_cat_spotcheck.py build              # refuses to overwrite
    uv run python detail_cat_spotcheck.py export <judge_dir>  # 6 batches of 100
    uv run python detail_cat_spotcheck.py merge <judge_dir> "Opus 5.5" "Sonnet 5.5" "Haiku 5.5"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from ub_type_spotcheck import DATA, load, note_text, form_text  # same folder

OUT = DATA / "PB4108 detail_cat - LLM spot-check.xlsx"
UB_SPOTCHECK = DATA / "PB4108 UB Type_backfill - LLM spot-check.xlsx"
SEED = 20261211
PER_SOURCE = 300
FLOOR = 10
N_JUDGES = 3
VERDICTS = ["CONFIRM", "REJECT", "CANT_TELL"]
MAIN_ORDER = ["Resignation", "Business Reason", "Service Dissatisfaction", "For Record", "Other/Unknown"]

INPUTS = [("spot_id", 8), ("source", 11), ("Ticket no.", 12), ("Date Disengagement", 12),
          ("note", 60), ("form fields", 55), ("detail_cat", 30)]
REFERENCE = [("main_cat", 18), ("sub_cat", 22), ("UB Type_backfill", 30), ("Master Reason_backfill", 18)]
DERIVATION = [("label_source", 12), ("label_evidence", 45), ("UB Type_backfill_basis", 18)]
JUDGE = [(f"llm{j}_{k}", w) for j in range(1, N_JUDGES + 1)
         for k, w in (("model", 12), ("verdict", 11), ("suggested_detail_cat", 28),
                      ("suggested_main_cat", 16), ("reason", 45))]
RESULT = [("confirmations (0-3)", 12), ("rejections", 10), ("cant_tell", 10), ("judged", 8),
          ("main_cat change votes", 12)]

JUDGE_BRIEF = """\
You are checking one label per ticket: detail_cat, the most specific reason category for a
Cloudstaff staff disengagement (why the staff member stopped working for the client).

For each ticket you get: the disengagement date, the free-text note (Reason for Disengagement),
the form fields that were filled in, and the detail_cat under test. options.json lists every
allowed detail_cat with its main_cat, sub_cat and definition. Judge against the definitions.

Rules used to build the label:
1. A specific reason in the note wins. If the note and the form fields give DIFFERENT reasons
   (e.g. note says the client cut budget, form says performance), follow the note.
2. If the note gives no reason (blank, 'Voluntary'/'Involuntary' only, 'Resigned', 'Other'),
   the form fields decide.
3. If the note gives only a GENERIC reason (e.g. 'Business Reason', 'Staff resignation',
   'Service dissatisfaction', 'Performance issue', 'Attendance') and the form fields give a more
   specific reason of the same kind, the specific one is correct. A '<something>_general' label in
   that case is WRONG: REJECT it and suggest the specific detail_cat. '_general' is right only
   when neither the note nor the form gives anything more specific.
4. A performance exit recorded as a resignation counts as performance, not resignation.
5. Business reasons = any client decision NOT caused by the staff member's performance,
   attendance, misconduct or health. Role eliminated / restructure counts there.
6. When both performance and attendance problems are stated, either is acceptable.
7. Client gone unresponsive / account deactivated for non-payment = non-payment category.

Verdict:
- CONFIRM   the label is correct (if two detail_cats fit equally well and the label is one, CONFIRM).
- REJECT    another detail_cat fits clearly better. Give it in suggested_detail_cat (exact value).
- CANT_TELL the note and form fields do not give enough to decide.

Every row needs its own one-sentence reason quoting the words in THAT ticket's note or form
fields you relied on. Judge each ticket on its own.
"""


def options(cats: pd.DataFrame) -> pd.DataFrame:
    o = cats[["main_cat", "sub_cat", "detail_cat", "detail_cat definition"]].dropna(subset=["detail_cat"])
    return o.rename(columns={"detail_cat definition": "definition"}).reset_index(drop=True)


def excluded_tickets() -> set:
    if not UB_SPOTCHECK.exists():
        return set()
    ws = load_workbook(UB_SPOTCHECK, read_only=True)["Spot-check"]
    it = ws.iter_rows(values_only=True)
    i = next(it).index("Ticket no.")
    return {r[i] for r in it}


def allocate(counts: pd.Series, n: int) -> dict:
    """Proportional allocation with a floor of FLOOR per cell (largest remainder)."""
    floor = {k: min(FLOOR, v) for k, v in counts.items()}
    rest = n - sum(floor.values())
    extra = {k: max(v - floor[k], 0) for k, v in counts.items()}
    tot = sum(extra.values())
    raw = {k: rest * extra[k] / tot for k in counts.index}
    alloc = {k: floor[k] + int(raw[k]) for k in counts.index}
    for k in sorted(raw, key=lambda k: raw[k] - int(raw[k]), reverse=True)[: n - sum(alloc.values())]:
        alloc[k] += 1
    return alloc


def build_sample(d: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    d = d.copy()
    d["source"] = d["label_source"].map(
        lambda s: "note" if str(s).startswith("note") else ("form fields" if s == "form fields" else "rule"))
    pop = d[d["source"] != "rule"].groupby(["source", "main_cat"]).size().rename("population")
    pool = d[(d["source"] != "rule") & ~d["Ticket no."].isin(excluded_tickets())]
    frames, plan = [], []
    for src in ("note", "form fields"):
        avail = pool[pool["source"] == src].groupby("main_cat").size()
        for mc, k in allocate(avail, PER_SOURCE).items():
            cell = pool[(pool["source"] == src) & (pool["main_cat"] == mc)]
            frames.append(cell.sample(k, random_state=SEED))
            plan.append((src, mc, int(pop[(src, mc)]), k))
    s = pd.concat(frames).sample(frac=1, random_state=SEED).reset_index(drop=True)
    s.insert(0, "spot_id", [f"D{i:03d}" for i in range(1, len(s) + 1)])
    return s, pd.DataFrame(plan, columns=["source", "main_cat", "population", "sampled"])


def write(sample: pd.DataFrame, plan: pd.DataFrame, opts: pd.DataFrame) -> None:
    wb = Workbook()
    hdr = Font(bold=True, color="FFFFFF")
    wrap = Alignment(wrap_text=True, vertical="top")
    fills = {n: "1F4E78" for n, _ in INPUTS}
    fills.update({n: "2E75B6" for n, _ in REFERENCE})
    fills.update({n: "7F7F7F" for n, _ in DERIVATION})
    fills.update({n: ("C65911", "548235", "7030A0")[i // 5] for i, (n, _) in enumerate(JUDGE)})
    fills.update({n: "000000" for n, _ in RESULT})

    ws = wb.active
    ws.title = "Spot-check"
    cols = INPUTS + REFERENCE + DERIVATION + JUDGE + RESULT
    for i, (name, w) in enumerate(cols, 1):
        c = ws.cell(1, i, name)
        c.font, c.fill = hdr, PatternFill("solid", fgColor=fills[name])
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    col = {name: get_column_letter(i) for i, (name, _) in enumerate(cols, 1)}
    vc = [col[f"llm{j}_verdict"] for j in range(1, N_JUDGES + 1)]
    smc = [col[f"llm{j}_suggested_main_cat"] for j in range(1, N_JUDGES + 1)]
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
        ws[f"{col['confirmations (0-3)']}{r}"] = "=" + "+".join(f'({v}{r}="CONFIRM")' for v in vc)
        ws[f"{col['rejections']}{r}"] = "=" + "+".join(f'({v}{r}="REJECT")' for v in vc)
        ws[f"{col['cant_tell']}{r}"] = "=" + "+".join(f'({v}{r}="CANT_TELL")' for v in vc)
        ws[f"{col['judged']}{r}"] = f'=COUNTA({",".join(f"{v}{r}" for v in vc)})'
        m = col["main_cat"]
        ws[f"{col['main_cat change votes']}{r}"] = "=" + "+".join(
            f'AND({v}{r}="REJECT",{s}{r}<>"",{s}{r}<>{m}{r})' for v, s in zip(vc, smc))

    last = len(sample) + 1
    dv = DataValidation(type="list", formula1=f'"{",".join(VERDICTS)}"', allow_blank=True)
    ws.add_data_validation(dv)
    for v in vc:
        dv.add(f"{v}2:{v}{last}")
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
    ws.row_dimensions[1].height = 45
    ws.column_dimensions.group(col[DERIVATION[0][0]], col[DERIVATION[-1][0]], hidden=True, outline_level=1)

    # ---- Summary -----------------------------------------------------------
    sm = wb.create_sheet("Summary")
    rng = lambda c: f"'Spot-check'!${c}$2:${c}${last}"
    sc, jc, srcc, mcc, chg = (col["confirmations (0-3)"], col["judged"], col["source"],
                              col["main_cat"], col["main_cat change votes"])
    full = f"{rng(jc)},{N_JUDGES}"

    def title(t):
        sm.append([t])
        sm[f"A{sm.max_row}"].font = Font(bold=True)

    title("Tickets by number of LLM confirmations (fully judged rows only, unweighted)")
    sm.append(["confirmations", "tickets", "share", "label from note", "label from form fields"])
    f0 = sm.max_row + 1
    for k in range(N_JUDGES + 1):
        r = sm.max_row + 1
        sm.append([k, f"=COUNTIFS({rng(sc)},{k},{full})", f'=IFERROR(B{r}/SUM($B${f0}:$B${f0 + N_JUDGES}),"")',
                   f'=COUNTIFS({rng(sc)},{k},{full},{rng(srcc)},"note")',
                   f'=COUNTIFS({rng(sc)},{k},{full},{rng(srcc)},"form fields")'])
    sm.append(["total", f"=SUM(B{f0}:B{f0 + N_JUDGES})", "", f"=SUM(D{f0}:D{f0 + N_JUDGES})",
               f"=SUM(E{f0}:E{f0 + N_JUDGES})"])
    sm.append([])
    title("By label source x main_cat (weights = tickets in population; 7 rule tickets not sampled)")
    sm.append(["source", "main_cat", "population", "sampled", "judged", "0", "1", "2", "3",
               "share >=2 confirm", "main_cat change (>=2 votes)", "share main change"])
    top = sm.max_row + 1
    plan = plan.assign(_o=plan["main_cat"].map({m: i for i, m in enumerate(MAIN_ORDER)})).sort_values(["source", "_o"])
    for p in plan.itertuples():
        r = sm.max_row + 1
        cell = f'{rng(srcc)},$A{r},{rng(mcc)},$B{r}'
        sm.append([p.source, p.main_cat, p.population, f"=COUNTIFS({cell})", f"=COUNTIFS({cell},{full})"]
                  + [f"=COUNTIFS({cell},{full},{rng(sc)},{k})" for k in range(N_JUDGES + 1)]
                  + [f'=IFERROR((H{r}+I{r})/E{r},"")', f'=COUNTIFS({cell},{full},{rng(chg)},">=2")',
                     f'=IFERROR(K{r}/E{r},"")'])
    bot = sm.max_row
    # Weighted share = sum(population * hits / judged) / sum(population) over judged cells.
    C, E = f"C{top}:C{bot}", f"E{top}:E{bot}"
    w = lambda hits: (f'=IFERROR(SUMPRODUCT({C},{hits},1/({E}+({E}=0)))'
                      f'/SUMPRODUCT({C},--({E}>0)),"")')
    sm.append(["weighted overall", "", f"=SUM(C{top}:C{bot})", f"=SUM(D{top}:D{bot})", f"=SUM(E{top}:E{bot})",
               "", "", "", "", w(f"H{top}:H{bot}+I{top}:I{bot}"), "", w(f"K{top}:K{bot}")])
    for c, wd in zip("ABCDEFGHIJKL", (14, 24, 11, 9, 8, 6, 6, 6, 6, 12, 14, 12)):
        sm.column_dimensions[c].width = wd

    op = wb.create_sheet("detail_cat options")
    op.append(list(opts.columns))
    for r in opts.itertuples(index=False):
        op.append(list(r))
    for c, wd in zip("ABCD", (22, 26, 34, 120)):
        op.column_dimensions[c].width = wd
    for c in op[1]:
        c.font = Font(bold=True)

    jb = wb.create_sheet("Judge brief")
    jb.column_dimensions["A"].width = 110
    for line in JUDGE_BRIEF.splitlines():
        jb.append([line])

    ab = wb.create_sheet("About")
    ab.column_dimensions["A"].width = 28
    ab.column_dimensions["B"].width = 110
    for row in [
        ("Checks", "detail_cat only. Routing detail_cat -> UB Type_backfill is accepted and not checked."),
        ("Sample", f"{len(sample)} tickets (seed {SEED}) not in the UB Type spot-check: {PER_SOURCE} with the label from "
                   f"the note, {PER_SOURCE} from the form fields, split across main_cat in proportion (min {FLOOR} per cell). "
                   "The 7 rule tickets (test / cancelled) are not sampled."),
        ("Dark blue columns", "What each judge sees: note, form fields (non-empty only), detail_cat."),
        ("Light blue columns", "Reference for the reviewer only (main_cat, sub_cat, UB Type_backfill, Master Reason_backfill). NOT shown to judges."),
        ("Grey columns (collapsed)", "How the label was derived. NOT shown to judges."),
        ("Judge columns", "Per LLM: model, verdict, suggested_detail_cat (if REJECT), its main_cat (filled at merge), reason."),
        ("confirmations (0-3)", "Number of judges whose verdict is CONFIRM."),
        ("main_cat change votes", "Number of judges whose REJECT suggestion sits in a different main_cat than the label."),
        ("Generic note rule", "User decision 2026-12-01: a generic note + a more specific form reason -> the specific detail_cat; '_general' is then wrong."),
    ]:
        ab.append(row)
    for r in ab.iter_rows():
        for c in r:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(OUT)


def build() -> None:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} exists; move it away first (it may hold judge verdicts).")
    d, cats = load()
    sample, plan = build_sample(d)
    write(sample, plan, options(cats))
    print(f"wrote {OUT}  ({len(sample)} rows)")
    print(plan.to_string(index=False))


def export(judge_dir: Path, batch_size: int = 100) -> None:
    wb = load_workbook(OUT, read_only=True)
    rows = list(wb["Spot-check"].iter_rows(values_only=True))
    h = rows[0]
    tickets = []
    for r in rows[1:]:
        d = dict(zip(h, r))
        tickets.append({"spot_id": d["spot_id"], "date": str(d["Date Disengagement"])[:10],
                        "note": d["note"] or "", "form_fields": d["form fields"] or "",
                        "label_under_test": d["detail_cat"]})
    opts = [dict(zip(("main_cat", "sub_cat", "detail_cat", "definition"), r))
            for r in wb["detail_cat options"].iter_rows(min_row=2, values_only=True)]
    judge_dir.mkdir(parents=True, exist_ok=True)
    (judge_dir / "options.json").write_text(json.dumps(opts, indent=1, ensure_ascii=False), encoding="utf-8")
    (judge_dir / "brief.txt").write_text(JUDGE_BRIEF, encoding="utf-8")
    for b in range(0, len(tickets), batch_size):
        n = b // batch_size + 1
        (judge_dir / f"tickets_b{n}.json").write_text(
            json.dumps(tickets[b:b + batch_size], indent=1, ensure_ascii=False), encoding="utf-8")
        for j in range(1, N_JUDGES + 1):
            (judge_dir / f"llm{j}_b{n}").mkdir(exist_ok=True)
    print(f"{len(tickets)} tickets in {-(-len(tickets) // batch_size)} batches -> {judge_dir}")


def merge(judge_dir: Path, models: dict[int, str]) -> None:
    opts = json.loads((judge_dir / "options.json").read_text(encoding="utf-8"))
    main_of = {o["detail_cat"]: o["main_cat"] for o in opts}
    expected = set()
    for f in judge_dir.glob("tickets_b*.json"):
        expected |= {t["spot_id"] for t in json.loads(f.read_text(encoding="utf-8"))}
    wb = load_workbook(OUT)
    ws = wb["Spot-check"]
    h = {c.value: c.column for c in ws[1]}
    row_of = {ws.cell(r, 1).value: r for r in range(2, ws.max_row + 1)}
    for j, model in models.items():
        resp = []
        for f in sorted(judge_dir.glob(f"llm{j}_b*/responses.json")):
            resp += json.loads(f.read_text(encoding="utf-8"))
        ids = [x["spot_id"] for x in resp]
        assert len(ids) == len(set(ids)) and set(ids) == expected, \
            f"llm{j}: {len(ids)} responses do not match the {len(expected)} exported tickets"
        for x in resp:
            v = x["verdict"]
            s = (x.get("suggested_detail_cat") or "").strip()
            assert v in VERDICTS, f"llm{j} {x['spot_id']}: bad verdict {v!r}"
            assert v != "REJECT" or s in main_of, f"llm{j} {x['spot_id']}: suggested {s!r} not an option"
            r = row_of[x["spot_id"]]
            ws.cell(r, h[f"llm{j}_model"], model)
            ws.cell(r, h[f"llm{j}_verdict"], v)
            ws.cell(r, h[f"llm{j}_suggested_detail_cat"], s or None)
            ws.cell(r, h[f"llm{j}_suggested_main_cat"], main_of.get(s) if v == "REJECT" else None)
            ws.cell(r, h[f"llm{j}_reason"], x.get("reason", "")).alignment = Alignment(wrap_text=True, vertical="top")
        print(f"llm{j} ({model}): {len(resp)} verdicts merged")
    wb.save(OUT)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        build()
    elif cmd == "export":
        export(Path(sys.argv[2]))
    elif cmd == "merge":
        merge(Path(sys.argv[2]), {i + 1: m for i, m in enumerate(sys.argv[3:3 + N_JUDGES])})
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
