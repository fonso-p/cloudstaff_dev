"""UK Renewable Energy Planning Database (REPD, DESNZ) for renewable-energy leads: project portfolio & dated milestones.

GOV.UK publishes REPD under the Open Government Licence (no API key): every UK renewable electricity project >= 150 kW
(solar PV, onshore/offshore wind, battery storage, hydro, biomass) with operator/applicant, MW capacity, status, and
dated milestones (Planning Permission Granted, Under Construction, Operational).

Writes into `<collected>` (for the chosen `--list`):
  repd_projects.csv  one row per matched lead: project count, total MW, technologies, status breakdown, match basis
  repd_events.csv    dated milestone events within lookback (Planning Permission Granted, Under Construction,
                     or large >=5 MW commissioning -> `Expansion / new office`, source=`repd`, match=`name`)

Usage (run by `python -m cloudstaff_dev.leads run <list>`):
  python -m cloudstaff_dev.signals.registers.repd [--list non_apollo_emea] [--download] [--lookback-days 365]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import json
import os
import re
import sqlite3
import urllib.request
from collections import Counter, defaultdict

from bs4 import BeautifulSoup
import pandas as pd

from cloudstaff_dev.common import paths
from cloudstaff_dev.common.company_keys import name_key

REPD_DIR = str(paths.REGISTERS / "repd")
PUB_URL = "https://www.gov.uk/government/publications/renewable-energy-planning-database-quarterly-extract"
UA = "Cloudstaff-MI/1.0 (renewable planning register check)"


def download_latest() -> str | None:
    """Fetch the latest REPD CSV from GOV.UK into REPD_DIR; returns cached file path."""
    os.makedirs(REPD_DIR, exist_ok=True)
    req = urllib.request.Request(PUB_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", "replace")
    soup = BeautifulSoup(html, "html.parser")
    csv_links = [
        a["href"] for a in soup.find_all("a", href=True)
        if a["href"].lower().endswith(".csv") and "csv-preview" not in a["href"].lower()
    ]
    if not csv_links:
        print(f"REPD: no CSV link found on {PUB_URL}")
        return None
    url = next((u for u in csv_links if "repd" in u.lower()), csv_links[0])
    if url.startswith("/"):
        url = "https://www.gov.uk" + url
    fname = os.path.basename(url.split("?")[0])
    dest = os.path.join(REPD_DIR, fname)
    if not os.path.exists(dest):
        print(f"REPD: downloading {url} -> {dest}")
        req_f = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req_f, timeout=120) as r, open(dest, "wb") as fh:
            fh.write(r.read())
    else:
        print(f"REPD: cached {dest}")
    return dest


def latest_cached() -> str | None:
    files = sorted(glob.glob(os.path.join(REPD_DIR, "*.csv")), key=os.path.getmtime)
    return files[-1] if files else None


def _col(cols, *candidates) -> str | None:
    low = {c.strip().lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in low:
            return low[cand.lower()]
    for cand in candidates:
        for k, orig in low.items():
            if cand.lower() in k:
                return orig
    return None


def _parse_date(v) -> str:
    s = str(v or "").strip()
    if not s or s.lower() in ("nan", "nat", "none", "-"):
        return ""
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d-%b-%y", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(s[:15], fmt).date().isoformat()
        except ValueError:
            continue
    ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
    return "" if pd.isna(ts) else ts.date().isoformat()


def _lead_keys(companies_csv: str, db_path: str) -> dict[str, set[str]]:
    """company_id -> set of normalised name keys (company_name, aliases, CH registered_name)."""
    reg_names = {}
    if db_path and os.path.exists(db_path):
        with sqlite3.connect(db_path) as con:
            for cid, data in con.execute("SELECT company_id, data FROM registry_records"):
                try:
                    d = json.loads(data)
                    if d.get("name"):
                        reg_names[cid] = d["name"]
                except Exception:
                    pass
    out = {}
    with open(companies_csv, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            cid = r["company_id"]
            ctx = str(r.get("context") or "").lower()
            # Keep matching tight: skip accountancy/non-energy rows when context says so
            if "accountan" in ctx:
                continue
            raw_names = [r.get("company_name", "")] + [x.strip() for x in (r.get("aliases") or "").split(";") if x.strip()]
            if cid in reg_names:
                raw_names.append(reg_names[cid])
            keys = set()
            for nm in raw_names:
                k = name_key(nm)
                if not k:
                    continue
                # 2+ word keys, or distinctive 1-word keys (>=6 chars) for renewable-energy leads
                if len(k.split()) >= 2 or (len(k) >= 6 and "renewable" in ctx):
                    keys.add(k)
            if keys:
                out[cid] = keys
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    paths.add_list_args(ap)
    ap.add_argument("--download", action="store_true", help="fetch the newest REPD CSV from GOV.UK")
    ap.add_argument("--lookback-days", type=int, default=365, help="milestone event lookback in days")
    a = paths.resolve_list_args(ap.parse_args(argv))

    csv_path = download_latest() if a.download else latest_cached()
    if not csv_path:
        csv_path = download_latest()
    if not csv_path or not os.path.exists(csv_path):
        raise SystemExit(f"REPD: no CSV available in {REPD_DIR}")

    lead_keys = _lead_keys(a.companies, a.db)
    # Invert key -> list of company_ids
    key_to_leads = defaultdict(list)
    for cid, ks in lead_keys.items():
        for k in ks:
            key_to_leads[k].append(cid)

    # Read REPD CSV (GOV.UK CSVs are sometimes cp1252 / latin-1)
    try:
        df = pd.read_csv(csv_path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    except UnicodeDecodeError:
        df = pd.read_csv(csv_path, dtype=str, encoding="cp1252", keep_default_na=False)

    c_op = _col(df.columns, "Operator (or Applicant)", "Operator")
    c_site = _col(df.columns, "Site Name")
    c_tech = _col(df.columns, "Technology Type")
    c_mw = _col(df.columns, "Installed Capacity (MWelec)", "Installed Capacity")
    c_stat = _col(df.columns, "Development Status (short)", "Development Status")
    c_grant = _col(df.columns, "Planning Permission Granted")
    c_const = _col(df.columns, "Under Construction")
    c_oper = _col(df.columns, "Operational")
    c_subm = _col(df.columns, "Planning Application Submitted")
    c_ref = _col(df.columns, "Ref ID")

    if not c_op:
        raise SystemExit(f"REPD: could not locate Operator column in {csv_path} (cols: {list(df.columns)[:12]})")

    cutoff = (dt.date.today() - dt.timedelta(days=a.lookback_days)).isoformat()
    today_iso = dt.date.today().isoformat()
    by_lead = defaultdict(list)
    events = []

    for row in df.to_dict("records"):
        op_raw = str(row.get(c_op) or "").strip()
        if not op_raw:
            continue
        # Operators are occasionally slash- or comma-separated JVs; check full string and parts
        op_keys = {name_key(op_raw)}
        for part in re.split(r"\s*/\s*|\s*;\s*|\s+&\s+", op_raw):
            pk = name_key(part)
            if pk and len(pk.split()) >= 2:
                op_keys.add(pk)
        matched_cids = set()
        for k in op_keys:
            if k in key_to_leads:
                matched_cids.update(key_to_leads[k])
        if not matched_cids:
            continue

        site = str(row.get(c_site) or "").strip() if c_site else ""
        tech = str(row.get(c_tech) or "").strip() if c_tech else ""
        stat = str(row.get(c_stat) or "").strip() if c_stat else ""
        ref = str(row.get(c_ref) or "").strip() if c_ref else ""
        try:
            mw = float(str(row.get(c_mw) or "").replace(",", "").strip()) if c_mw else 0.0
        except ValueError:
            mw = 0.0

        d_grant = _parse_date(row.get(c_grant)) if c_grant else ""
        d_const = _parse_date(row.get(c_const)) if c_const else ""
        d_oper = _parse_date(row.get(c_oper)) if c_oper else ""
        d_subm = _parse_date(row.get(c_subm)) if c_subm else ""

        for cid in matched_cids:
            by_lead[cid].append({"op": op_raw, "site": site, "tech": tech, "mw": mw, "stat": stat, "ref": ref})
            # Dated milestones within lookback (ignore future/corrupt dates > today)
            milestones = [
                (d_const, "Under construction", True),
                (d_grant, "Planning permission granted", True),
                (d_oper, "Commissioned / operational", mw >= 5.0),
                (d_subm, "Planning application submitted", mw >= 20.0),
            ]
            for d_iso, label, keep in milestones:
                if keep and d_iso and cutoff <= d_iso <= today_iso:
                    mw_s = f"{mw:,.1f} MW " if mw > 0 else ""
                    headline = f"{label}: {site or 'UK renewable project'} ({mw_s}{tech})".strip()
                    detail = f"{mw_s}{tech} ({stat}) — REPD #{ref}" if ref else f"{mw_s}{tech} ({stat})"
                    events.append({
                        "company_id": cid, "date": d_iso, "category": "Expansion / new office",
                        "headline": headline, "detail": detail.strip(), "url": PUB_URL,
                        "publisher": "UK REPD (DESNZ)", "source": "repd", "match": "name",
                    })

    os.makedirs(a.out, exist_ok=True)
    proj_rows = []
    for cid, items in sorted(by_lead.items()):
        # Drop abandoned/refused/withdrawn from active MW count while still counting active pipeline
        active = [x for x in items if not re.search(r"refused|withdrawn|abandoned|decommissioned|expired", x["stat"], re.I)]
        use = active or items
        tech_c = Counter(x["tech"] for x in use if x["tech"])
        stat_c = Counter(x["stat"] for x in use if x["stat"])
        ops = sorted({x["op"] for x in items})
        proj_rows.append({
            "company_id": cid,
            "repd_match": "name",
            "repd_operators": "; ".join(ops[:5]),
            "repd_projects": len(use),
            "repd_mw": round(sum(x["mw"] for x in use), 2),
            "repd_techs": ", ".join(t for t, _ in tech_c.most_common(3)),
            "repd_statuses": "; ".join(f"{k}: {v}" for k, v in stat_c.most_common(4)),
            "repd_operational": sum(1 for x in use if "operational" in x["stat"].lower()),
            "repd_under_construction": sum(1 for x in use if "under construction" in x["stat"].lower()),
            "repd_awaiting_construction": sum(1 for x in use if "awaiting construction" in x["stat"].lower()),
            "repd_in_planning": sum(1 for x in use if "application submitted" in x["stat"].lower() or "in planning" in x["stat"].lower()),
        })

    proj_cols = ["company_id", "repd_match", "repd_operators", "repd_projects", "repd_mw", "repd_techs",
                 "repd_statuses", "repd_operational", "repd_under_construction", "repd_awaiting_construction", "repd_in_planning"]
    ev_cols = ["company_id", "date", "category", "headline", "detail", "url", "publisher", "source", "match"]
    proj_df = pd.DataFrame(proj_rows, columns=proj_cols)
    ev_df = pd.DataFrame(events, columns=ev_cols).drop_duplicates(["company_id", "date", "headline"]).sort_values("date", ascending=False)

    proj_out = os.path.join(a.out, "repd_projects.csv")
    ev_out = os.path.join(a.out, "repd_events.csv")
    proj_df.to_csv(proj_out, index=False, encoding="utf-8-sig")
    ev_df.to_csv(ev_out, index=False, encoding="utf-8-sig")
    print(f"REPD ({os.path.basename(csv_path)}): {len(df):,} rows -> matched {len(proj_df)} leads "
          f"({proj_df['repd_projects'].sum() if len(proj_df) else 0} active projects, "
          f"{proj_df['repd_mw'].sum() if len(proj_df) else 0:,.1f} MW), {len(ev_df)} events in last {a.lookback_days}d")


if __name__ == "__main__":
    main()
