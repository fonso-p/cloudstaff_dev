"""Match email domains to MyStaff clients (Data superset/MS_Client_details.csv).

Tiers, first hit wins:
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


def domain_map(email_domains: pd.Series, clients: pd.DataFrame) -> pd.DataFrame:
    """One row per email domain that matches a client: domain, shortcode, all_shortcodes, match tier."""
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
        lab = label(r)
        for tier, hit in (("domain", by_dom.get(r)), ("label", by_lab.get(lab)), ("name", by_name.get(lab)),
                          ("prefix", None)):
            if tier == "prefix":
                hit = prefix_hit(lab)
            if hit:
                rows.append({"email_domain": d, "shortcode": hit[0], "all_shortcodes": ";".join(hit), "match": tier})
                break
    return pd.DataFrame(rows, columns=["email_domain", "shortcode", "all_shortcodes", "match"])
