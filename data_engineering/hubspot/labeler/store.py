"""Labels for one dataset: kept in a JSON file next to the workbooks, and copied into the workbook's own columns.

The JSON file (OneDrive `Hubspot email analysis/labels/<id>.json`) is the source of truth. Every answer is
saved there at once, so nothing is lost when the workbook is open in Excel or gets rebuilt by its script.
The labels are then copied into the workbook's label columns, so the existing scoring scripts read them.

Each time a workbook is read (on start, and whenever its file changes), the two are merged per cell:
- a cell typed in Excel since the last copy wins, so you can still label in Excel;
- an empty cell where a label was copied before means the workbook was rebuilt: the label is put back;
- otherwise the JSON value stands.
Rows are matched on the dataset's key, so labels follow their row through a rebuild, and new rows in the
sheet simply show up as to do. Labels whose row has left the sheet are kept in the JSON file.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import shutil
import threading
import time
from pathlib import Path

import openpyxl

from datasets import LABELS_DIR

KEY_SEP = "||"


def norm(v) -> str:
    """A cell as display text: blank for empty, dates without a zero time, whole floats without '.0'."""
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0):
            return v.strftime("%Y-%m-%d")
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float):
        if v != v:  # NaN
            return ""
        return str(int(v)) if v.is_integer() else str(round(v, 4))
    s = str(v).strip()
    return "" if s.lower() == "nan" else s


def label_cols(spec: dict) -> list[str]:
    out = []
    for f in spec["fields"]:
        out += f["cols"] if f["type"] == "flags" else [f["col"]]
    return out


def visible(field: dict, vals: dict) -> bool:
    return all(vals.get(c, "") in allowed for c, allowed in (field.get("when") or {}).items())


def is_done(spec: dict, vals: dict) -> bool:
    for f in spec["fields"]:
        if not f.get("required") or not visible(f, vals):
            continue
        cols = f["cols"] if f["type"] == "flags" else [f["col"]]
        if any(not vals.get(c) for c in cols):
            return False
    return True


def now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class Dataset:
    def __init__(self, spec: dict):
        self.spec = spec
        self.id = spec["id"]
        self.path = Path(spec["file"])
        self.cols = label_cols(spec)
        self.lock = threading.RLock()
        self.store_path = LABELS_DIR / f"{self.id}.json"
        self.store = self._load_store()
        self.rows: list[dict] = []     # every sheet column, as text, plus "_key"
        self.xvals: dict = {}          # key -> {label col: value now in the workbook}
        self.mtime = None
        self.sync = "ok"               # ok | pending | excel_open | missing | error
        self.sync_msg = ""
        self.last_copy = None
        self.last_change = 0.0

    # ------------------------------------------------------------------ JSON store
    def _load_store(self) -> dict:
        LABELS_DIR.mkdir(parents=True, exist_ok=True)
        if self.store_path.exists():
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            bdir = LABELS_DIR / "backup"
            bdir.mkdir(exist_ok=True)
            daily = bdir / f"{self.id}-{dt.date.today():%Y%m%d}.json"
            if not daily.exists():
                shutil.copy2(self.store_path, daily)
            return data
        return {"dataset": self.id, "rows": {}}

    def _save_store(self) -> None:
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.store, ensure_ascii=False, indent=1), encoding="utf-8")
        for i in range(5):                     # OneDrive can hold the file for a moment
            try:
                os.replace(tmp, self.store_path)
                break
            except PermissionError:
                time.sleep(0.3 * (i + 1))
        self._write_csv()

    def _write_csv(self) -> None:
        """A flat copy of the labels, for scripts and quick looks (one row per labelled item)."""
        path = LABELS_DIR / f"{self.id}.csv"
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(self.spec["key"] + self.cols + ["skipped", "done", "updated"])
                for k, e in self.store["rows"].items():
                    vals = e.get("values", {})
                    w.writerow(k.split(KEY_SEP) + [vals.get(c, "") for c in self.cols]
                               + ["Y" if e.get("skipped") else "", "Y" if is_done(self.spec, vals) else "",
                                  e.get("updated", "")])
        except PermissionError:
            pass                                # open in Excel: the next save will write it

    # ------------------------------------------------------------------ reading the workbook
    def refresh(self) -> None:
        """Re-read the workbook if it changed on disk, and merge it with the store."""
        with self.lock:
            if not self.path.exists():
                self.rows, self.xvals, self.mtime = [], {}, None
                self.sync, self.sync_msg = "missing", "Workbook not created yet"
                return
            m = self.path.stat().st_mtime
            if m == self.mtime:
                return
            try:
                rows = self._read_rows()
            except PermissionError:
                self.sync, self.sync_msg = "excel_open", "Can't read the workbook while Excel is saving it"
                return
            except Exception as e:
                self.sync, self.sync_msg = "error", f"Can't read the workbook: {e}"
                return
            self.rows, self.mtime = rows, m
            self._merge()
            if self.sync in ("missing", "error"):
                self.sync, self.sync_msg = "ok", ""
            if self.dirty():
                self.sync = "pending"

    def _read_rows(self) -> list[dict]:
        wb = openpyxl.load_workbook(self.path, read_only=True, data_only=True)
        try:
            rows = self._sheet_rows(wb, self.spec["sheet"])
            rs = self.spec.get("reveal_sheet")
            if rs and rs["sheet"] in wb.sheetnames:
                model = {r[rs["key"]]: r for r in self._sheet_rows(wb, rs["sheet"])}
                for r in rows:
                    for c, v in model.get(r.get(rs["key"], ""), {}).items():
                        r[f"model:{c}"] = v
        finally:
            wb.close()
        lk = self.spec.get("lookup")
        if lk and Path(lk["file"]).exists():   # columns the sheet lacks (e.g. a complaint's thread id)
            import pandas as pd
            t = pd.read_parquet(lk["file"], columns=[lk["key"], *lk["cols"]]).drop_duplicates(lk["key"])
            t = {norm(k): {c: norm(v) for c, v in zip(lk["cols"], vals)}
                 for k, *vals in t.itertuples(index=False, name=None)}
            for r in rows:
                for c, v in t.get(r.get(lk["key"], ""), {}).items():
                    r.setdefault(c, v)
        for r in rows:
            r["_key"] = KEY_SEP.join(r.get(k, "") for k in self.spec["key"])
        return [r for r in rows if r["_key"].strip(KEY_SEP)]

    @staticmethod
    def _sheet_rows(wb, sheet: str) -> list[dict]:
        it = wb[sheet].iter_rows(values_only=True)
        head = [norm(h) for h in next(it)]
        return [{h: norm(v) for h, v in zip(head, row) if h} for row in it if any(v is not None for v in row)]

    def _merge(self) -> None:
        srows = self.store["rows"]
        imported = 0
        self.xvals = {}
        for r in self.rows:
            k = r["_key"]
            x = {c: r.get(c, "") for c in self.cols}
            self.xvals[k] = x
            e = srows.get(k)
            if e is None:
                if any(x.values()):              # labelled in Excel before the tool saw it
                    v = {c: s for c, s in x.items() if s}
                    srows[k] = {"values": v, "synced": dict(v), "updated": now(), "source": "excel"}
                    imported += 1
                continue
            vals, syn = e.setdefault("values", {}), e.setdefault("synced", {})
            for c in self.cols:
                xv = x[c]
                if xv and xv != syn.get(c, ""):  # typed in Excel since the last copy: Excel wins
                    vals[c] = syn[c] = xv
                    e["updated"], e["source"] = now(), "excel"
                    imported += 1
        if imported:
            self._save_store()

    # ------------------------------------------------------------------ labelling
    def save_label(self, key: str, values: dict, skipped: bool) -> dict:
        with self.lock:
            e = self.store["rows"].setdefault(key, {"values": {}, "synced": {}})
            e["values"] = {c: str(v).strip() for c, v in values.items() if c in self.cols and str(v).strip()}
            e["skipped"] = bool(skipped)
            e["updated"], e["source"] = now(), "tool"
            self._save_store()
            self.last_change = time.time()
            if self.dirty():
                self.sync = "pending"
            return self.row_state(key)

    def row_state(self, key: str) -> dict:
        e = self.store["rows"].get(key, {})
        vals = e.get("values", {})
        return {"values": vals, "skipped": bool(e.get("skipped")), "done": is_done(self.spec, vals)}

    def progress(self) -> dict:
        keys = [r["_key"] for r in self.rows]
        states = [self.row_state(k) for k in keys]
        done = sum(s["done"] for s in states)
        skipped = sum(s["skipped"] and not s["done"] for s in states)
        orphans = len(set(self.store["rows"]) - set(keys)) if self.rows else 0
        return {"total": len(keys), "done": done, "skipped": skipped, "todo": len(keys) - done - skipped,
                "orphans": orphans}

    def summary(self) -> dict:
        s = {k: self.spec.get(k) for k in ("id", "title", "description", "make", "score")}
        s.update(file=str(self.path), file_name=self.path.name, exists=self.path.exists(),
                 sync=self.sync, sync_msg=self.sync_msg, last_copy=self.last_copy, **self.progress())
        return s

    # ------------------------------------------------------------------ copying into the workbook
    def dirty(self) -> dict:
        """key -> {col: value} where the workbook differs from the store."""
        out = {}
        for k, x in self.xvals.items():
            vals = self.store["rows"].get(k, {}).get("values", {})
            diff = {c: vals.get(c, "") for c in self.cols if vals.get(c, "") != x.get(c, "")}
            if diff:
                out[k] = diff
        return out

    def excel_lock_file(self) -> Path:
        return self.path.with_name("~$" + self.path.name)

    def copy_to_excel(self) -> None:
        with self.lock:
            changes = self.dirty()
            if not changes or not self.path.exists():
                if self.sync == "pending":
                    self.sync, self.sync_msg = "ok", ""
                return
            if self.excel_lock_file().exists():
                self.sync, self.sync_msg = "excel_open", "Close the workbook in Excel to copy the labels in"
                return
            try:
                wb = openpyxl.load_workbook(self.path)
                ws = wb[self.spec["sheet"]]
                head = [norm(c.value) for c in ws[1]]
                for c in self.cols:              # a label column the sheet lacks is added at the end
                    if c not in head:
                        ws.cell(row=1, column=len(head) + 1, value=c)
                        head.append(c)
                col_ix = {h: i + 1 for i, h in enumerate(head)}
                key_ix = [col_ix[k] for k in self.spec["key"]]
                for r in range(2, ws.max_row + 1):
                    k = KEY_SEP.join(norm(ws.cell(row=r, column=i).value) for i in key_ix)
                    for c, v in changes.get(k, {}).items():
                        ws.cell(row=r, column=col_ix[c], value=v or None)
                tmp = self.path.with_name(self.path.stem + ".labeler-tmp.xlsx")
                wb.save(tmp)
                wb.close()
                os.replace(tmp, self.path)
            except PermissionError:
                self.sync, self.sync_msg = "excel_open", "Close the workbook in Excel to copy the labels in"
                return
            except Exception as e:
                self.sync, self.sync_msg = "error", f"Copy into the workbook failed: {e}"
                return
            for k, diff in changes.items():
                self.xvals[k].update(diff)
                e = self.store["rows"].get(k)
                if e is not None:
                    e.setdefault("synced", {}).update(diff)
            self._save_store()
            self.mtime = self.path.stat().st_mtime
            self.sync, self.sync_msg, self.last_copy = "ok", "", now()
