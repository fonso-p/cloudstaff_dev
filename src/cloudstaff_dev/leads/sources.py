"""Source adapters for lead lists: Apollo CSV exports and non-Apollo spreadsheets (e.g. Deal 500 3.xlsx).

Both `prepare.py` (companies.csv / parents.csv for the collectors) and `pipeline.py` (leads + contacts DataFrames for
grading) read through this module, dispatched by `list.toml`'s `source_format` (`apollo` or `deal500_xlsx`).
"""

from __future__ import annotations

import datetime as dt
import glob
import hashlib
import os
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import pandas as pd

from cloudstaff_dev.common.company_keys import clean_name, root_domain, split_renamed
from cloudstaff_dev.common.industry import INDUSTRY_SECTOR

from .apollo import extract_apollo, standardise as standardise_apollo
from .helpers import blank, domain, industry_group
from .rules import COUNTRY_CODE, GOAL, SENIORITY_ORDER

COUNTRY_CODES_EXTRA = {
    **COUNTRY_CODE,
    "uk": "UK", "gb": "UK", "great britain": "UK", "england": "UK", "scotland": "UK", "wales": "UK",
    "spain": "ES", "france": "FR", "germany": "DE", "netherlands": "NL", "italy": "IT",
    "denmark": "DK", "norway": "NO", "sweden": "SE", "finland": "FI", "belgium": "BE",
    "switzerland": "CH", "portugal": "PT", "poland": "PL", "austria": "AT",
}

# Clients Overview column names -> clean display names (fixes 'Consultanices' typo in source sheet)
ROLE_COL_CLEAN = {
    "investors": "Investors",
    "developers": "Developers",
    "epc's - utility": "EPC - Utility",
    "epc's - c&i": "EPC - C&I",
    "consultanices": "Consultancies",
    "consultancies": "Consultancies",
}

# Explicit aliases bridging Sheet1 names <-> Clients Overview names when wording diverges
CLIENTS_OVERVIEW_ALIASES = {
    "ampyrsolareurope": ["ampyrsolar"],
    "bayware": ["baywa"],
    "britishsolarrenewables": ["bsr"],
    "cleanearthenergy": ["cleanearth"],
    "freshelectricalsolar": ["freshelectricalsolutions"],
    "genfit": ["genfitltd"],
    "ibvogt": ["ibvogtgmbh"],
    "mainstreamrenewablepower": ["mainstreamrenewables"],
    "octopusenergy": ["octopusrenewables", "octopusinvestments"],
    "powersystemsconsultants": ["pscpowersystemsconsultants"],
    "recurrentenergy": ["canadiansolar"],
    "ssw": ["sswuk"],
    "syzygyconsulting": ["syzygy"],
    "vikingrenewables": ["vikingrenewable"],
    "vysus": ["lloydsregister"],
    "zestecassetmanagement": ["zestec"],
}

LEGAL_ENTITY_RE = re.compile(
    r"\(([^()]{3,90}\b(?:ltd\.?|limited|plc|llp|llc|inc\.?|gmbh|s\.?a\.?|b\.?v\.?|a/s|group|holdings|uk|renewables|energy|power|solutions|accountants|accountancy)\b[^()]*)\)",
    re.I,
)
UK_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|[A-Z]{1,2}\d[A-Z\d]?)\b")
NOT_A_CONTACT_RE = re.compile(
    r"^(not confirmed|not found|not publicly named|not individually named|now part of|n/?a|none|tbc|unknown|uk entity|see |contact )",
    re.I,
)
PARENT_NOTE_RE = re.compile(
    r"(?:part of|subsidiary of|owned by|now trading as|now part of)\s+(?:the\s+)?(?:6th-generation\s+family-owned\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,55}?)(?:\s*(?:\(|,|;|—|–|\.|$))",
    re.I,
)
PUBLIC_LISTED_RE = re.compile(r"\b(publicly listed|ibex ?35|ftse|nasdaq|nyse|euronext|aim[- ]listed|stock exchange)\b", re.I)
DISSOLVED_NOTE_RE = re.compile(r"\b(dissolved|liquidat\w*|administrat\w*|defunct|wound up|ceased trading)\b", re.I)
REBRAND_PARENS_RE = re.compile(r"^(.+?)\s*\(\s*now\s+(?:trading\s+as\s+)?([^()]+?)\s*\)\s*$", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
POSTNOMINAL_RE = re.compile(r",?\s*\b(?:MBE|OBE|CBE|FCA|FCCA|ACCA|ACA|ACMA|CGMA|CTA|AAT|PhD|BSc|MSc|MBA|BA)\b\.?", re.I)


def _fold_norm(s: str) -> str:
    """Normalise company names for cross-sheet matching: fold diacritics (Ø->o, ē->e), strip parens & legal words."""
    s = str(s or "").replace("Ø", "O").replace("ø", "o")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\([^)]*\)", " ", s).lower()
    s = re.sub(r"\b(ltd|limited|plc|llp|llc|inc|gmbh|uk|group)\b", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _clean_website(raw: str) -> tuple[str, str, bool]:
    """Return (clean_root_domain, extra_note, is_dissolved) from a potentially annotated website string."""
    s = str(raw or "").strip()
    if not s or s.lower() in ("nan", "none", "n/a", "not found", "not published"):
        return "", "", False
    dissolved = bool(DISSOLVED_NOTE_RE.search(s))
    if dissolved:
        return "", s, True
    note = ""
    # Split off parenthetical note or unreachable/redirects commentary
    m_par = re.search(r"\(([^()]+)\)", s)
    if m_par:
        note = m_par.group(1).strip()
        s = re.sub(r"\([^()]*\)", "", s).strip()
    if re.search(r"\bunreachable\b", s, re.I):
        note = "; ".join(filter(None, [note, s]))
        s = re.sub(r"\bunreachable\b.*$", "", s, flags=re.I).strip()
    # Multiple URLs separated by ' / ' or whitespace -> take the first valid host
    first = re.split(r"\s+/\s+|\s+", s)[0].strip(" ,;")
    # Fix 'korkia.fi/com' style shorthand
    if re.search(r"\.[a-z]{2,4}/[a-z]{2,4}$", first, re.I):
        first = first.split("/")[0]
    dom = root_domain(first) or domain(first)
    if "." not in dom or " " in dom:
        return "", "; ".join(filter(None, [note, raw])), dissolved
    return dom, note, dissolved


def _extract_city(address: str, country: str) -> str:
    """Best-effort UK/EMEA city or locality from a free-text address."""
    s = str(address or "").strip()
    if not s or re.search(r"^(not confirmed|not found|not published|uk operations|ireland\b)", s, re.I):
        return ""
    # Remove parentheticals like '(HQ)' or '(Ablaze Green Energy Solutions Ltd)'
    s = re.sub(r"\([^()]*\)", "", s)
    # If there is a semicolon (e.g. 'Stirling, Scotland; Registered: ...' or 'UK: ...; US HQ: ...'), keep the first UK/HQ part
    s = s.split(";")[0]
    s = re.sub(r"^(UK|HQ|Registered|Formerly)\s*:\s*", "", s, flags=re.I).strip()
    # Strip trailing UK postcode and country words
    s = UK_POSTCODE_RE.sub("", s)
    parts = [p.strip(" ,.-") for p in s.split(",") if p.strip(" ,.-")]
    drop = {"uk", "united kingdom", "england", "scotland", "wales", "northern ireland", "spain", "ireland", "great britain"}
    parts = [p for p in parts if p.lower() not in drop and not re.match(r"^\d{4,6}\b", p)]
    if not parts:
        return ""
    # Usually the city is the second-to-last or last remaining token (e.g. '..., Bristol' or '..., Camberley, Surrey')
    counties = {
        "surrey", "essex", "norfolk", "suffolk", "cambridgeshire", "kent", "sussex", "west sussex", "east sussex",
        "hertfordshire", "berkshire", "buckinghamshire", "oxfordshire", "hampshire", "devon", "cornwall", "somerset",
        "dorset", "wiltshire", "gloucestershire", "warwickshire", "worcestershire", "staffordshire", "derbyshire",
        "nottinghamshire", "leicestershire", "lincolnshire", "northamptonshire", "bedfordshire", "cheshire", "lancashire",
        "yorkshire", "north yorkshire", "west yorkshire", "south yorkshire", "east yorkshire", "cumbria", "durham",
        "northumberland", "tyne and wear", "merseyside", "greater manchester", "west midlands", "midlothian",
        "lanarkshire", "aberdeenshire", "fife", "stirlingshire", "moray", "highland", "gwynedd", "powys",
    }
    if len(parts) >= 2 and parts[-1].lower() in counties:
        cand = parts[-2]
    else:
        cand = parts[-1]
    # Avoid returning a street address with numbers as city
    if re.match(r"^\d+\s", cand) and len(parts) >= 2:
        cand = parts[-1]
    return cand[:50]


def _infer_seniority(title: str) -> str:
    t = str(title or "").lower()
    if re.search(r"\b(owner|proprietor)\b", t):
        return "Owner"
    if re.search(r"\b(co-?founder|founder)\b", t):
        return "Founder"
    if re.search(r"\b(ceo|cfo|coo|cto|cio|chief\s+\w+\s+officer|chair(?:man|woman|person)?|president)\b", t):
        return "C Suite"
    if re.search(r"\b(partner|principal)\b", t):
        return "Partner"
    if re.search(r"\b(vp|vice[- ]president)\b", t):
        return "VP"
    if re.search(r"\b(head of|head)\b", t):
        return "Head"
    if re.search(r"\b(managing director|director|\bmd\b)\b", t):
        return "Director"
    if re.search(r"\b(manager)\b", t):
        return "Manager"
    return "Director" if t else ""


def _parse_contacts(raw_sc: str, raw_phone: str, country: str) -> tuple[list[dict], str, str, bool]:
    """Parse `Senior Contact` + `Phone Number` into (contacts, parent_note, extra_note, is_publicly_listed)."""
    s = str(raw_sc or "").strip()
    phone = str(raw_phone or "").strip()
    email = ""
    em = EMAIL_RE.search(phone)
    if em:
        email = em.group(0).lower()
        phone = EMAIL_RE.sub("", phone).strip(" ,;/()")
    if re.search(r"^(not found|not published|n/?a|none|nan)$", phone, re.I):
        phone = ""

    is_listed = bool(PUBLIC_LISTED_RE.search(s))
    pm = PARENT_NOTE_RE.search(s)
    parent_note = pm.group(1).strip(" .;,") if pm else ""

    if not s or s.lower() == "nan" or NOT_A_CONTACT_RE.search(s):
        extra = ""
        m_par = re.search(r"\(([^()]+)\)", s)
        if m_par:
            extra = m_par.group(1).strip()
        return [], parent_note, extra, is_listed

    extra_notes = []
    # Handle "Rachel Clare Salmon or Jonathan Stockton (active Directors)"
    m_shared_title = re.match(r"^(.+?)\s*\(([^()]+)\)\s*$", s)
    if m_shared_title and re.search(r"\bor\b|\band\b|&", m_shared_title.group(1)):
        names_part, shared_title = m_shared_title.group(1).strip(), m_shared_title.group(2).strip()
        people = [x.strip() for x in re.split(r"\s+(?:or|and)\s+|\s*&\s*", names_part) if x.strip()]
        contacts = []
        for nm in people:
            nm_clean = POSTNOMINAL_RE.sub("", nm).strip(" ,")
            if len(nm_clean.split()) >= 2:
                contacts.append({
                    "name": nm_clean, "title": shared_title, "seniority": _infer_seniority(shared_title),
                    "email": email or None, "email_status": None, "phone": phone or None, "linkedin": None, "country": country,
                })
        return contacts, parent_note, "; ".join(extra_notes), is_listed

    # Standard single contact: "Name (Title)" or "Name, Title" or bare "First Last"
    name, title = s, ""
    m_paren = re.match(r"^([^()]+?)\s*\(([^()]+)\)\s*$", s)
    if m_paren:
        name, title = m_paren.group(1).strip(), m_paren.group(2).strip()
    elif "," in s:
        p1, p2 = s.split(",", 1)
        # Distinguish "Sandra Richardson, ACMA" vs "Marc Scambler, CEO"
        name, title = p1.strip(), p2.strip()
    name = POSTNOMINAL_RE.sub("", name).strip(" ,;-")
    if re.search(r"newly appointed", title, re.I):
        extra_notes.append(title)
    if not name or NOT_A_CONTACT_RE.search(name):
        return [], parent_note, "; ".join(extra_notes), is_listed
    contact = {
        "name": name,
        "title": title or "Senior Contact",
        "seniority": _infer_seniority(title) or "Director",
        "email": email or None,
        "email_status": None,
        "phone": phone or None,
        "linkedin": None,
        "country": country,
    }
    return [contact], parent_note, "; ".join(extra_notes), is_listed


def _load_clients_overview(xlsx_path: Path) -> dict[str, set[str]]:
    """Map folded company name -> set of clean value-chain roles from the 'Clients Overview' sheet."""
    try:
        xl = pd.ExcelFile(xlsx_path)
    except Exception:
        return {}
    if "Clients Overview" not in xl.sheet_names:
        return {}
    co = pd.read_excel(xlsx_path, sheet_name="Clients Overview")
    role_map: dict[str, set[str]] = defaultdict(set)
    for col in co.columns:
        if str(col).startswith("Unnamed"):
            continue
        role = ROLE_COL_CLEAN.get(str(col).strip().lower(), str(col).strip())
        for v in co[col].dropna().astype(str):
            k = _fold_norm(v)
            if k:
                role_map[k].add(role)
    return role_map


def _roles_for_company(name: str, role_map: dict[str, set[str]]) -> list[str]:
    k = _fold_norm(name)
    roles = set(role_map.get(k, set()))
    for alias in CLIENTS_OVERVIEW_ALIASES.get(k, []):
        roles |= role_map.get(alias, set())
    return sorted(roles)


def _read_deal500_records(folder: Path, lst) -> tuple[list[dict], list[dict], list[str], int, str]:
    """Read Deal 500-style Excel file(s) -> deduplicated company records, contacts, file list, raw count, extract date."""
    files = sorted(
        f for f in glob.glob(str(folder / "*.xlsx"))
        if not os.path.basename(f).startswith("~$")
    )
    if not files:
        return [], [], [], 0, dt.date.today().isoformat()

    raw_frames = []
    role_map: dict[str, set[str]] = defaultdict(set)
    latest_mtime = 0.0
    for f in files:
        p = Path(f)
        latest_mtime = max(latest_mtime, p.stat().st_mtime)
        for k, vs in _load_clients_overview(p).items():
            role_map[k] |= vs
        xl = pd.ExcelFile(p)
        sheet = "Sheet1" if "Sheet1" in xl.sheet_names else xl.sheet_names[0]
        df = pd.read_excel(p, sheet_name=sheet, dtype=str).assign(_file=p.name)
        raw_frames.append(df)

    raw = pd.concat(raw_frames, ignore_index=True)
    extract_date = dt.datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d")

    # Group duplicates by canonical domain OR identical folded company name within the same industry
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    seen_dom: dict[tuple[str, str], tuple[str, str]] = {}
    seen_name: dict[tuple[str, str], tuple[str, str]] = {}
    for r in raw.to_dict("records"):
        raw_name = str(r.get("Company Name") or "").strip()
        if not raw_name or raw_name.lower() == "nan":
            continue
        ind = str(r.get("Industry") or "").strip()
        dom, _, _ = _clean_website(r.get("Website", ""))
        fn = _fold_norm(raw_name)
        ind_l = ind.lower()
        key = (seen_dom.get((dom, ind_l)) if dom else None) or seen_name.get((fn, ind_l))
        if key is None:
            key = (dom if dom else fn, ind_l)
        if dom:
            seen_dom[(dom, ind_l)] = key
        if fn:
            seen_name[(fn, ind_l)] = key
        grouped[key].append(r)

    records, contacts_all = [], []
    # First pass of cleaned names for split_renamed cross-checks
    others = {}
    for key, rs in grouped.items():
        r0 = rs[0]
        dom, _, _ = _clean_website(r0.get("Website", ""))
        others[key] = (clean_name(str(r0.get("Company Name") or "")), dom)

    for key, rs in grouped.items():
        r0 = rs[0]
        raw_name = str(r0.get("Company Name") or "").strip()
        ind_raw = str(r0.get("Industry") or "").strip()
        country_raw = str(r0.get("Country") or "").strip()
        country = COUNTRY_CODES_EXTRA.get(country_raw.lower(), country_raw or "UK")

        # Merge fields across duplicate rows (e.g. one row may have a cleaner URL or contact)
        dom, ws_note, ws_dissolved = "", "", False
        for r in rs:
            d, n, dis = _clean_website(r.get("Website", ""))
            dom = dom or d
            if n and n not in ws_note:
                ws_note = "; ".join(filter(None, [ws_note, n]))
            ws_dissolved = ws_dissolved or dis

        # Check parenthetical rebrand "(now ABO Energy)" or website note "(now trading as RSK Renewables)"
        former_name, name_note, name_check = None, None, False
        shown_name = clean_name(raw_name)
        search_name = shown_name
        m_reb = REBRAND_PARENS_RE.match(raw_name)
        if m_reb:
            former_name = clean_name(m_reb.group(1))
            search_name = clean_name(m_reb.group(2))
            shown_name = f"{search_name} (was {former_name})"
            name_note = "parenthetical rebrand in source"
        else:
            rn = split_renamed(shown_name, [dom], [v for k, v in others.items() if k != key])
            if rn:
                if rn.get("former_name"):
                    former_name = rn["former_name"]
                    search_name = rn["name"]
                    shown_name = f"{search_name} (was {former_name})"
                name_note = rn.get("basis")
                name_check = bool(rn.get("check"))

        # Check website "now trading as X"
        m_tr = re.search(r"now trading as\s+([A-Z][A-Za-z0-9&'.\- ]{2,50})", ws_note, re.I)
        aliases = []
        if m_tr:
            tr_name = m_tr.group(1).strip()
            if tr_name.lower() != search_name.lower():
                aliases.append(tr_name)
                name_note = "; ".join(filter(None, [name_note, f"trading as {tr_name}"]))

        # Strip disambiguating parenthetical from search name (e.g. 'BNRG (Renewables)' -> search 'BNRG Renewables' / alias)
        m_dis = re.match(r"^([^()]+?)\s*\(([^()]+)\)\s*$", search_name)
        if m_dis and not former_name:
            base_n, paren_n = m_dis.group(1).strip(), m_dis.group(2).strip()
            if len(base_n.split()) == 1 and paren_n.lower() in ("renewables", "construction", "renewable", "energy"):
                search_name = f"{base_n} {paren_n}"
                aliases.append(base_n)
            elif base_n.lower() in paren_n.lower():
                search_name = paren_n
                aliases.append(base_n)
            else:
                search_name = base_n
                aliases.append(paren_n)

        # Extract legal entity names from Address parentheticals (huge boost for Companies House!)
        addr_best = next((str(r.get("Address") or "").strip() for r in rs if not blank(r.get("Address"))), "")
        for r in rs:
            for m_ent in LEGAL_ENTITY_RE.finditer(str(r.get("Address") or "")):
                ent = m_ent.group(1).strip()
                if ent.lower() != search_name.lower() and ent not in aliases:
                    aliases.append(ent)
        city = _extract_city(addr_best, country)

        # Parse contacts, phones, parent & listed notes across duplicate rows
        row_contacts = []
        parent_note, extra_notes, is_listed, best_phone = "", [], False, ""
        if ws_note:
            extra_notes.append(ws_note)
            pm_w = PARENT_NOTE_RE.search(ws_note)
            if pm_w:
                parent_note = pm_w.group(1).strip(" .;,")
        for r in rs:
            ph_raw = str(r.get("Phone Number") or "").strip()
            if not best_phone and ph_raw and not re.search(r"^(not found|not published|n/?a|none|nan)$", ph_raw, re.I) and "@" not in ph_raw:
                best_phone = ph_raw
            cs, p_note, e_note, listed = _parse_contacts(r.get("Senior Contact", ""), ph_raw, country)
            row_contacts.extend(cs)
            if p_note and not parent_note:
                parent_note = p_note
            if e_note and e_note not in extra_notes:
                extra_notes.append(e_note)
            is_listed = is_listed or listed

        # Deduplicate parsed contacts by lower name
        seen_c = set()
        dedup_contacts = []
        for c in row_contacts:
            ck = c["name"].lower()
            if ck not in seen_c:
                seen_c.add(ck)
                dedup_contacts.append(c)

        # Clients Overview value-chain roles
        roles = _roles_for_company(raw_name, role_map)
        if not roles and former_name:
            roles = _roles_for_company(former_name, role_map)
        if not roles and search_name != raw_name:
            roles = _roles_for_company(search_name, role_map)

        # Deterministic ID
        raw_id = hashlib.sha1(f"{key[0]}|{key[1]}".encode("utf-8")).hexdigest()[:10]
        acc_id = f"{lst.account_prefix}{raw_id}"
        co_id = f"{lst.id_prefix}{raw_id}"

        # Market & Cloudstaff industry group
        list_name, targets = next(
            ((n, t) for k, (n, t) in lst.list_target.items() if k in ind_raw.lower()),
            (ind_raw, set()),
        )
        grp = industry_group(ind_raw, lst.industry_aliases)

        source_notes = "; ".join(dict.fromkeys(x for x in extra_notes if x)) or None
        source_dissolved = ws_dissolved or bool(DISSOLVED_NOTE_RE.search(addr_best))

        records.append({
            "company_id": co_id,
            "account_id": acc_id,
            "company_name": shown_name,
            "search_name": search_name,
            "apollo_name": raw_name,
            "former_name": former_name,
            "name_note": name_note,
            "name_check": name_check,
            "duplicate_of": None,
            "duplicate_of_name": None,
            "goal": GOAL,
            "industry": grp,
            "industry_raw": ind_raw,
            "industry_sector": INDUSTRY_SECTOR.get(grp) if grp else None,
            "employee_band": None,
            "employee_count": None,
            "size_source": None,
            "region": country,
            "lead_list": list_name,
            "list_target": ", ".join(sorted(targets)),
            "city": city or None,
            "address": addr_best or None,
            "company_phone": best_phone or None,
            "website_domain": dom,
            "email_domain": next((c["email"].split("@")[-1] for c in dedup_contacts if c.get("email")), ""),
            "annual_revenue": None,
            "apollo_latest_funding": None,
            "parent_company": parent_note or None,
            "pitch": "",
            "company_linkedin": None,
            "_on_target": (grp in targets) if targets else None,
            "sic_us": None,
            "naics": None,
            "source_roles": "; ".join(roles) or None,
            "source_notes": source_notes,
            "source_dissolved": source_dissolved,
            "is_publicly_listed": is_listed,
            "aliases": ";".join(aliases),
        })
        for c in dedup_contacts:
            contacts_all.append({"account_id": acc_id, **c})

    return records, contacts_all, files, int(len(raw)), extract_date


def prepare_deal500(lst, inputs, overrides: dict, lookback_days: int) -> tuple[list[dict], list[dict], str, list[str]]:
    """Build scraper `companies.csv` and `parents.csv` rows for a Deal 500-style Excel input."""
    folder = Path(inputs[0]) if inputs else lst.inputs
    records, contacts, files, n_raw, _ = _read_deal500_records(folder, lst)
    if not records:
        raise SystemExit(f"no rows read from {folder}")

    def apply_overrides(row, also=""):
        o = overrides.get(row["company_name"].lower()) or overrides.get(also.lower()) or {}
        for k in ("aliases", "context", "ambiguous"):
            v = (o.get(k) or "").strip()
            if v:
                if k == "aliases" and row.get("aliases"):
                    row[k] = ";".join(dict.fromkeys(row[k].split(";") + v.split(";")))
                else:
                    row[k] = v
        return row

    companies, parents, renamed = [], {}, []
    for r in records:
        row = {
            "company_id": r["company_id"],
            "company_name": r["search_name"],
            "website": r["website_domain"],
            "location": r["city"] or "",
            "country": r["region"],
            "aliases": r["aliases"],
            "context": r["industry_raw"],
            "ticker": "",
            "ambiguous": "",
            "employees": "",
            "lookback_days": lookback_days,
        }
        apply_overrides(row, also=r["apollo_name"])
        companies.append(row)
        if r["former_name"]:
            renamed.append(f"  {r['apollo_name']} -> {r['search_name']}: {r['name_note']}")
        if r["parent_company"]:
            pkey = _fold_norm(r["parent_company"])
            if pkey and pkey not in parents and pkey != _fold_norm(r["search_name"]):
                prow = {
                    **{k: "" for k in row},
                    "company_id": f"parent-{pkey[:24]}",
                    "company_name": r["parent_company"],
                    "website": "",
                    "country": r["region"],
                    "lookback_days": lookback_days,
                }
                parents[pkey] = apply_overrides(prow)

    msg = (f"read {n_raw} rows from {len(files)} file(s) -> {len(companies)} unique companies "
           f"({sum(1 for c in companies if c['website'])} with a website, "
           f"{sum(1 for c in companies if c['aliases'])} with legal-entity/trading aliases), "
           f"{len(contacts)} parsed contacts, {len(parents)} parent companies")
    return companies, list(parents.values()), msg, renamed


def load_leads(lst) -> tuple[pd.DataFrame, pd.DataFrame, list[str], int, str]:
    """Load `(leads_df, contacts_df, files, raw_count, extract_date)` for the current list."""
    if lst.source_format == "apollo":
        raw, files = extract_apollo(lst.inputs)
        leads, contacts = standardise_apollo(raw)
        if "size_source" not in leads.columns:
            leads["size_source"] = leads["employee_count"].map(lambda v: "Apollo" if pd.notna(v) else None)
        for col in ("source_roles", "source_notes", "company_phone", "address"):
            if col not in leads.columns:
                leads[col] = None
        for col in ("source_dissolved", "is_publicly_listed"):
            if col not in leads.columns:
                leads[col] = False
        if "phone" not in contacts.columns:
            contacts["phone"] = None
        dates = pd.to_datetime(raw.get("Primary Email Last Verified At"), errors="coerce", utc=True).dropna()
        extract = max(dates).strftime("%Y-%m-%d") if len(dates) else dt.date.today().isoformat()
        return leads, contacts, files, int(len(raw)), extract

    if lst.source_format == "deal500_xlsx":
        records, contacts_list, files, n_raw, extract = _read_deal500_records(lst.inputs, lst)
        leads = pd.DataFrame(records).drop(columns=["company_id", "search_name", "aliases"], errors="ignore")
        cols = ["account_id", "name", "title", "seniority", "email", "email_status", "phone", "linkedin", "country"]
        contacts = pd.DataFrame(contacts_list, columns=cols)
        if len(contacts):
            contacts["_rank"] = contacts["seniority"].str.lower().map({s: i for i, s in enumerate(SENIORITY_ORDER)}).fillna(99)
            contacts = contacts.sort_values(["account_id", "_rank", "name"]).drop(columns="_rank").reset_index(drop=True)
        return leads, contacts, files, n_raw, extract

    raise SystemExit(f"unknown source_format {lst.source_format!r} in {lst.name}/list.toml")
