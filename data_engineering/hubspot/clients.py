"""Match email domains to MyStaff clients (Data superset/MS_Client_details.csv).

Tiers, first hit wins:
  0. confirmed  the user's own mapping: column `confirm_shortcode` of the `unmatched_domains` sheet in
              OneDrive `Hubspot email analysis/Hubspot gaps readout.xlsx` (written by gaps.py). A shortcode
              maps the domain to that client; NOT_CLIENT marks a known non-client (vendor, prospect) and
              keeps it out of the readout's to-do list. Re-run signals.py -> catalog.py (and timeline.py)
              afterwards, then `thread_sample.py prep --all --append` to label the new threads.
  1. domain   the email's registrable domain equals the client's website domain
              (subdomains dropped: corp.nexon.com.au -> nexon.com.au)
  2. label    the email domain's first label equals the website's first label
              (lickimat.com vs lickimat.com.au)
  3. name     the email domain's first label equals the client's squashed name or
              trading name (wipfli.com -> "Wipfli LLP"), at least 5 letters

A domain can belong to several shortcodes (related entities share a website); all are kept,
and `shortcode` is the active one with the most staff.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloudstaff_dev.common.company_keys import name_key  # noqa: E402
from _xl import DATA_DIR  # noqa: E402

CLIENTS_CSV = DATA_DIR / "Data superset" / "MS_Client_details.csv"
GAPS_XLSX = DATA_DIR / "Hubspot email analysis" / "Hubspot gaps readout.xlsx"
NOT_CLIENT = "NOT_CLIENT"
SECOND_LEVEL = {"com", "net", "org", "co", "gov", "edu", "ac", "asn", "id"}
FREEMAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.com.au", "yahoo.co.uk", "outlook.com", "hotmail.com",
    "hotmail.co.uk", "live.com", "live.com.au", "icloud.com", "me.com", "aol.com", "msn.com", "bigpond.com",
    "bigpond.net.au", "optusnet.com.au", "protonmail.com", "proton.me", "ymail.com",
}
CLOUDSTAFF = {"cloudstaff.com", "cloudstaff.com.au", "cloudstaff.co.uk", "cloudstaff.ph"}


def registrable(host: str | None) -> str | None:
    """'corp.nexon.com.au' -> 'nexon.com.au'; 'mail.acme.com' -> 'acme.com'."""
    if not host or not isinstance(host, str):
        return None
    h = host.lower().strip()
    h = re.sub(r"^[a-z]+://", "", h).split("/")[0].split("?")[0].split(":")[0].split("@")[-1]
    h = h.removeprefix("www.").strip(".")
    parts = [p for p in h.split(".") if p]
    if len(parts) < 2:
        return None
    n = 3 if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL else 2
    return ".".join(parts[-n:])


def label(dom: str | None) -> str | None:
    return re.sub(r"[^a-z0-9]", "", dom.split(".")[0]) if dom else None


def load_clients(path: Path = CLIENTS_CSV) -> pd.DataFrame:
    c = pd.read_csv(path, dtype=str)
    c["dom"] = c.website_url.map(registrable)
    c["staff"] = pd.to_numeric(c.total_staff, errors="coerce").fillna(0)
    c["is_active"] = c.active.eq("yes")
    c = c[c.internal_yes_no.ne("yes") & ~c.dom.isin(CLOUDSTAFF)]
    return c


def load_overrides(path: Path = GAPS_XLSX, clients: pd.DataFrame | None = None) -> dict[str, str]:
    """Registrable email domain -> confirmed shortcode (or NOT_CLIENT), from the gaps readout workbook."""
    if not path.exists():
        return {}
    try:
        df = pd.read_excel(path, sheet_name="unmatched_domains", dtype=str)
    except (ValueError, KeyError):
        return {}
    if "confirm_shortcode" not in df:
        return {}
    df = df.dropna(subset=["email_domain", "confirm_shortcode"])
    df["confirm_shortcode"] = df.confirm_shortcode.str.strip().str.upper()
    df = df[df.confirm_shortcode.ne("")]
    out = {registrable(d): s for d, s in zip(df.email_domain, df.confirm_shortcode) if registrable(d)}
    if clients is not None:
        unknown = sorted({s for s in out.values() if s != NOT_CLIENT} - set(clients.shortcode.str.upper()))
        if unknown:
            print(f"warning: confirmed shortcodes not in MyStaff, ignored: {unknown}")
            out = {d: s for d, s in out.items() if s not in unknown}
    return out


def domain_map(email_domains: pd.Series, clients: pd.DataFrame, overrides: dict | None = None) -> pd.DataFrame:
    """One row per email domain that matches a client: domain, shortcode, all_shortcodes, match tier.
    overrides: confirmed domain -> shortcode (default: load_overrides()); NOT_CLIENT domains never match."""
    if overrides is None:
        overrides = load_overrides(clients=clients)
    code_case = {s.upper(): s for s in clients.shortcode.dropna()}
    c = clients.sort_values(["is_active", "staff"], ascending=False)
    by_dom = c.dropna(subset=["dom"]).groupby("dom").shortcode.agg(list)
    c_lab = c.dropna(subset=["dom"]).assign(lab=lambda d: d.dom.map(label))
    by_lab = c_lab[c_lab.lab.str.len() >= 4].groupby("lab").shortcode.agg(list)
    names = pd.concat([
        c.assign(k=c.client_name.map(lambda s: name_key(s).replace(" ", "") if isinstance(s, str) else None)),
        c.assign(k=c.trading_name.map(lambda s: name_key(s).replace(" ", "") if isinstance(s, str) else None)),
    ])
    names = names[names.k.str.len() >= 5]
    by_name = names.groupby("k").shortcode.agg(lambda s: list(dict.fromkeys(s)))

    # tier 4 (prefix, lower confidence): one key starts with the other, both >= 5 chars,
    # and exactly one client qualifies ('veritasinv' / 'veritasinvestments', 'wipfli' / 'wipfliadvisory')
    keys = pd.concat([by_lab.rename("sc"), by_name.rename("sc")]).reset_index()
    keys.columns = ["k", "sc"]
    keys = keys[keys.k.str.len() >= 5]

    def prefix_hit(lab: str) -> list | None:
        if not lab or len(lab) < 5:
            return None
        hits = keys[[k.startswith(lab) or lab.startswith(k) for k in keys.k]]
        codes = list(dict.fromkeys(sc for lst in hits.sc for sc in lst))
        return codes if len(codes) == 1 else None

    rows = []
    for d in pd.Series(email_domains).dropna().unique():
        r = registrable(d)
        if not r or r in FREEMAIL or r in CLOUDSTAFF:
            continue
        if r in overrides:
            if overrides[r] != NOT_CLIENT:
                sc = code_case.get(overrides[r], overrides[r])
                rows.append({"email_domain": d, "shortcode": sc, "all_shortcodes": sc, "match": "confirmed"})
            continue
        lab = label(r)
        for tier, hit in (("domain", by_dom.get(r)), ("label", by_lab.get(lab)), ("name", by_name.get(lab)),
                          ("prefix", None)):
            if tier == "prefix":
                hit = prefix_hit(lab)
            if hit:
                rows.append({"email_domain": d, "shortcode": hit[0], "all_shortcodes": ";".join(hit), "match": tier})
                break
    return pd.DataFrame(rows, columns=["email_domain", "shortcode", "all_shortcodes", "match"])
