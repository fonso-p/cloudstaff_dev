"""Link Cloudstaff staff to the client emails that involve them. Rules only, no LLM.

Inputs: the SC Engagement List (who was placed with which client, and when), the pipeline's
messages.parquet and message_signals.parquet, and the StaffCentral roster cache (client-issued addresses).

For each message in a thread with a known client, the candidates are the staff engaged with that client
around the message date (engagement date - 30 days to disengagement date + 30 days). A candidate is linked by:
  sender      the message comes from their Cloudstaff username address or trusted client-issued address
  recipient   their address is in To/Cc
  full_name   a first name or nickname followed by the surname (surname may be one typo off)
  name        a first name, a first-name word or a nickname on its own (the nickname comes from the
              username: JoD -> Jo; BebotR -> Bebot for a Roberto)
Name matches look only at the message's own words (signals.own: cut at the sign-off/signature), and only
at capitalised words. A name that is also an ordinary word (Joy, Grace, May, Will, April) counts only in a
greeting or thanks line ("Hi Joy", "Thanks Joy") or with the surname. First names of 7+ letters may be
one typo off (Christine / Cristine); those rows have fuzzy = True.

When a name fits several candidates the tie is broken, in order, by: the candidate who takes part in the
thread (sender or recipient anywhere in it), the candidate engaged on the date itself rather than only in
the 30-day buffer, the closer form of the name (nickname or first word before a later first-name word).
Otherwise the row stays `ambiguous` with every candidate listed: nothing is guessed. A name that is also
the first name of a non-staff person in the thread (a client contact, a Cloudstaff account manager) is
not linked (`participant_clash`).

    python staff_mentions.py --work <pipeline dir> [--engagement <xlsx>] [--out <dir>] [--sample N]
    python staff_mentions.py --work <pipeline dir> --score     # precision per stratum from the hand-check workbook

Writes <out>/staff_mentions.parquet (one row per message x match), <out>/thread_staff.parquet (one row per
thread x linked staff member) and, with --sample, a review workbook for hand-checking. Local only: the
outputs hold staff names and addresses.
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrub import EMAIL, URL, client_issued_staff, load_roster  # noqa: E402
from pasted import drop_pasted  # noqa: E402
from signals import own_text  # noqa: E402
from _xl import DATA_DIR  # noqa: E402

ENGAGEMENT_XLSX = DATA_DIR / "SC Engagement List2026-11-15 09_48_04.xlsx"
REVIEW_XLSX = DATA_DIR / "Hubspot email analysis" / "Staff mentions - validation sample.xlsx"
BUFFER = pd.Timedelta(days=30)

# words that are names but also months, days or ordinary words, on top of the corpus's own common words
WEAK = set("""january february march april may june july august september october november december
monday tuesday wednesday thursday friday saturday sunday christmas easter christian angel angelica
precious princess prince king queen hope faith charity honey sunny lucky dear sweet star jewel pearl ruby
crystal summer winter autumn dawn sky rain love lovely happy joy grace will mark bill rose ivy amber
hazel olive jade cherry candy patience trust miracle heaven
jan feb mar apr jun jul aug sep sept oct nov dec""".split())
# first words that Filipino staff rarely go by when their username shows another name (Maria Lourdes -> LourdesR)
GENERIC_FIRST = {"maria", "mary", "john", "juan", "jose", "jo", "ma", "mark", "ana", "anna"}
# particles and abbreviations never used as a name on their own
SKIP = {"ma", "jr", "sr", "ii", "iii", "iv", "de", "del", "dela", "la", "san", "van", "von", "da", "dos"}

GREETING = re.compile(
    r"(?:^|\n)[ \t>*-]*(?:hi|hello|hey|heya|dear|good\s+(?:morning|afternoon|evening|day)|morning|"
    r"thanks|thank\s+you|thanks\s+again|many\s+thanks|cheers|kudos(?:\s+to)?|welcome|congrat\w*|"
    r"hi\s+team|hello\s+team)\b[^\n]{0,60}$", re.I)
# a name right after a sign-off is the writer's own signature ("Kind regards," then "[ Dana K." on the next line)
SIGNOFF = re.compile(
    r"(?:(?:kind|warm|best)\s+regards|regards|sincerely|best\s+wishes|best|cheers|warmly|respectfully|"
    r"thanks|thank\s+you|many\s+thanks|ty)\s*[,.!]?\s*\n[\s\[\-–—*_>]*$"
    r"|(?:kind|warm|best)\s+regards\s*[,.!]?[\s\[\-–—*_]*$", re.I)
WORD = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’]*")


def norm(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def words(s) -> list[str]:
    return re.findall(r"[a-z]+", norm(s)) if isinstance(s, str) else []


def within1(a: str, b: str) -> bool:
    """Edit distance at most 1 (one letter added, dropped or changed)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    i = 0
    while i < min(la, lb) and a[i] == b[i]:
        i += 1
    if la == lb:
        return a[i + 1:] == b[i + 1:]
    return a[i:] == b[i + 1:] if la < lb else a[i + 1:] == b[i:]


def deletions(w: str) -> set[str]:
    return {w[:i] + w[i + 1:] for i in range(len(w))}


# ------------------------------------------------------------------------------------------- inputs
def load_engagements(path: Path) -> pd.DataFrame:
    e = pd.read_excel(path, dtype=str).rename(columns={
        "Username": "username", "CSID": "csid", "First Name": "first", "Middle Name": "middle",
        "Last Name": "last", "Shortcode": "client", "Engagement Date": "start",
        "Disengagement Date": "end", "Engagement ID": "engagement_id", "Category": "category",
        "Employment Status": "employment_status"})
    e["start"] = pd.to_datetime(e.start, errors="coerce")
    e["end"] = pd.to_datetime(e.end, errors="coerce")
    e["handle"] = e.username.str.split("@").str[0]
    e["email"] = e.username.str.lower()
    return e[e.start.notna() & e.client.notna()]


def nickname(handle) -> str:
    """Cloudstaff handles are nickname + surname initial(s): JoD -> jo, BebotR -> bebot."""
    h = handle if isinstance(handle, str) else ""
    if re.search(r"[a-z][A-Z]{1,2}\d*$", h):
        nick = norm(re.sub(r"[A-Z]{1,2}\d*$", "", h))
        if len(nick) >= 3 and nick not in SKIP:
            return nick
    return ""


def staff_aliases(r) -> list[tuple[str, str]]:
    """(alias, kind) for one staff member: the whole first name, its first word, the nickname from the
    username, the handle itself. A later first-name word ("Kristine Mae" -> Mae) only when it is the
    nickname; Maria / John / Juan as first word only when the username doesn't show another name."""
    out = []
    fw = [w for w in words(r.first) if len(w) >= 3 and w not in SKIP]
    nick = nickname(r.handle)
    if len(words(r.first)) > 1:
        out.append((" ".join(words(r.first)), "first_full"))
    if fw and not (fw[0] in GENERIC_FIRST and nick and nick != fw[0]):
        out.append((fw[0], "first"))
    if nick:
        out.append((nick, "nickname"))
    h = r.handle if isinstance(r.handle, str) else ""
    if len(h) >= 4 and h.isalpha():
        out.append((h.lower(), "handle"))
    return out


RANK = {"handle": 0, "nickname": 1, "first_full": 1, "first": 1}


def common_words(own: pd.Series) -> set[str]:
    """Words used in lower case in at least 1 of 5 uses (same rule as scrub.build_scrubber)."""
    own = own.dropna()
    own = own.sample(min(len(own), 60000), random_state=1)
    lower, cap = Counter(), Counter()
    for t in own:
        t = EMAIL.sub(" ", URL.sub(" ", t))
        lower.update(re.findall(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])", t))
        cap.update(w.lower() for w in re.findall(r"(?<![A-Za-z])[A-Z][a-z]{2,}(?![A-Za-z])", t))
    return {w for w, n in lower.items() if n >= 25 and n >= 0.2 * cap[w]}


# ------------------------------------------------------------------------------------------- index
class ClientIndex:
    """Per-client lookup: alias -> [(csid, kind)], one-deletion variants of long aliases for fuzzy
    matches, and each staff member's engagement windows and surname."""

    def __init__(self, eng: pd.DataFrame):
        self.windows: dict[tuple[str, str], list[tuple]] = defaultdict(list)
        self.alias: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        self.dels: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
        self.person: dict[str, dict] = {}
        for r in eng.itertuples():
            self.windows[(r.client, r.csid)].append((r.start, r.end))
        for r in eng.drop_duplicates(["client", "csid"]).itertuples():
            last = " ".join(words(r.last))
            self.person.setdefault(r.csid, {"name": f"{str(r.first).title()} {str(r.last).title()}",
                                            "username": r.username, "last": last,
                                            "words": set(words(r.first)) | set(words(r.middle)) | set(words(r.last))})
            for a, kind in staff_aliases(r):
                if (r.csid, kind) not in {(c, k) for c, k in self.alias[r.client][a]}:
                    self.alias[r.client][a].append((r.csid, kind))
                if len(a) >= 8 and " " not in a and kind != "handle":
                    for d in deletions(a):
                        self.dels[r.client][d].add(a)

    def window(self, client: str, csid: str, when) -> str | None:
        """'in' when engaged on the date, 'buffer' when within 30 days of an engagement, else None."""
        best = None
        for s, e in self.windows.get((client, csid), []):
            end = e if pd.notna(e) else pd.Timestamp.max
            if s <= when <= end:
                return "in"
            if s - BUFFER <= when <= (end if end == pd.Timestamp.max else end + BUFFER):
                best = "buffer"
        return best

    def engaged_ever(self, client: str, csid: str) -> bool:
        return (client, csid) in self.windows

    def fuzzy(self, client: str, w: str) -> list[str]:
        if len(w) < 8:
            return []
        hits = set(self.dels[client].get(w, ()))
        for d in deletions(w):
            hits |= self.dels[client].get(d, set())
            if d in self.alias[client] and len(d) >= 8:
                hits.add(d)
        return [a for a in hits if a != w and within1(a, w)]


# ------------------------------------------------------------------------------------------- matching
def addr(x) -> str:
    return x.strip().lower() if isinstance(x, str) else ""


def addresses(s) -> list[str]:
    return [a.strip().lower() for a in re.split(r"[;,\s]+", s) if "@" in a] if isinstance(s, str) else []


def participants(rows: pd.DataFrame, client_staff: set[str], book: dict[str, tuple[set, str]]) -> dict[str, set]:
    """First name -> surnames ("" when unknown) of the thread's other people: anyone taking part who is
    not staff placed with this client. Cloudstaff addresses (account managers, staff of other clients)
    are named from the engagement list / roster; display names of senders; the first part of other
    addresses (jodi@..., michelle.lynch@...)."""
    out: dict[str, set] = defaultdict(set)
    for r in rows.itertuples():
        for a in addresses(r.to) + addresses(r.cc) + ([addr(r.from_email)] if addr(r.from_email) else []):
            if a in client_staff:
                continue
            if a in book:
                firsts, last = book[a]
                for f in firsts:
                    out[f].add(last)
            elif not a.endswith("@cloudstaff.com"):
                parts = re.split(r"[._-]", a.split("@")[0])
                if parts[0].isalpha() and len(parts[0]) >= 3:
                    out[parts[0]].add(parts[1] if len(parts) > 1 and parts[1].isalpha() else "")
        a = addr(r.from_email)
        if a and a not in client_staff and a not in book and isinstance(r.from_name, str):
            w = words(re.sub(r"\(.*?\)", " ", r.from_name))
            if w:
                out[w[0]].add(w[-1] if len(w) > 1 else "")
    return out


def find_names(text: str, client: str, idx: ClientIndex, common: set[str]):
    """Yield (start, end, written, alias_key, kind_hits, match, fuzzy, context) for name mentions."""
    toks = [(m.start(), m.end(), m.group(0)) for m in WORD.finditer(text)]
    i = 0
    al = idx.alias[client]
    while i < len(toks):
        s, e, w = toks[i]
        w = re.sub(r"['’]s$", "", w)
        if not w[0].isupper():
            i += 1
            continue
        key, span_end, fuzzy = None, i, False
        # a two-word first name ("Mark Anthony") before a one-word one
        if i + 1 < len(toks) and toks[i + 1][2][:1].isupper():
            two = norm(w) + " " + norm(toks[i + 1][2])
            if two in al:
                key, span_end = two, i + 1
        if key is None:
            n = norm(w)
            if n in al:
                key = n
            else:
                f = idx.fuzzy(client, n)
                if len(f) == 1:
                    key, fuzzy = f[0], True
        if key is None:
            i += 1
            continue
        # surname right after (one or two words: "Dela Cruz"), one typo allowed on 5+ letters
        cands = al[key]
        if SIGNOFF.search(text[max(0, s - 60): s]):
            i = span_end + 1
            continue
        if span_end + 1 < len(toks):
            # "Rosa Diaz" is not Rosa Cruz: a capitalised word straight after the first name must be
            # one of the candidate's own names (middle name, surname), unless it is an ordinary word
            nt = toks[span_end + 1]
            gap = text[toks[span_end][1]: nt[0]]
            nn = norm(nt[2])
            initial = len(nn) == 1 and text[nt[1]: nt[1] + 1] == "."          # "Dana K."
            if gap.isspace() and len(gap) <= 4 and nt[2][:1].isupper() and nn not in common and nn not in WEAK and (len(nn) > 1 or initial):
                keep = [(c, k) for c, k in cands
                        if (nn in idx.person[c]["words"] if len(nn) > 1 else idx.person[c]["last"][:1] == nn)]
                if not keep:
                    i = span_end + 1
                    continue
                cands = keep
        nxt = [norm(t[2]) for t in toks[span_end + 1: span_end + 4]]
        full = []
        for csid, kind in cands:
            last = idx.person[csid]["last"]
            n_last = len(last.split())
            got = " ".join(nxt[:n_last])
            if last and (got == last or (len(last) >= 5 and len(got) >= 5 and within1(got, last))):
                full.append((csid, kind))
        line_start = text.rfind("\n", 0, s) + 1
        greeting = bool(GREETING.search(text[max(0, line_start - 1): s]))
        if full:
            end_tok = toks[min(span_end + len(idx.person[full[0][0]]["last"].split()), len(toks) - 1)]
            yield s, end_tok[1], text[s:end_tok[1]], key, full, "full_name", fuzzy, "greeting" if greeting else "body"
            i = span_end + 1 + len(idx.person[full[0][0]]["last"].split())
            continue
        weak = key in common or key in WEAK
        if weak and not greeting:
            i = span_end + 1
            continue
        yield s, toks[span_end][1], text[s:toks[span_end][1]], key, cands, "name", fuzzy, "greeting" if greeting else "body"
        i = span_end + 1


def resolve(cands, client, when, idx, thread_staff) -> tuple[str | None, str, list[str]]:
    """Pick one staff member from name candidates, or none. Returns (csid, how, candidates in window)."""
    live = {}
    for csid, kind in cands:
        w = idx.window(client, csid, when)
        if w:
            r = RANK[kind]
            if csid not in live or r < live[csid][1]:
                live[csid] = (w, r)
    ids = sorted(live)
    if not ids:
        return None, "none_in_window", []
    if len(ids) == 1:
        return ids[0], "unique", ids
    for how, keep in (("participant", lambda c: c in thread_staff),
                      ("engaged_on_date", lambda c: live[c][0] == "in"),
                      ("closer_name", lambda c: live[c][1] == min(live[x][1] for x in ids))):
        sub = [c for c in ids if keep(c)]
        if len(sub) == 1:
            return sub[0], how, sorted(live)
        if sub:                                  # narrow, then try the next rule
            ids = sub
    return None, "ambiguous", sorted(live)


def run(work: Path, eng_path: Path) -> pd.DataFrame:
    eng = load_engagements(eng_path)
    idx = ClientIndex(eng)
    sig = pd.read_parquet(work / "signals" / "message_signals.parquet",
                          columns=["thread_id", "mkey", "sent", "party", "thread_client", "from_email", "from_name", "own"])
    msgs = pd.read_parquet(work / "threads" / "messages.parquet", columns=["mkey", "to", "cc", "logged_date", "text"])
    # Cloudstaff emails pasted into a non-Cloudstaff sender's message are not their words (signals.py does
    # the same from 2026-12-08; done here too so an older signals build gives the same result)
    other = (~sig.party.isin(["cloudstaff", "cs_staff"])
             & msgs.text.reindex(sig.index).str.contains("cloudstaff.com", case=False, na=False))
    sig.loc[other, "own"] = msgs.text.reindex(sig.index)[other].map(lambda t: own_text(drop_pasted(t)))
    msgs = msgs.drop(columns="text")
    common = common_words(sig.own)
    # first names of client-side people per client, from every sender the corpus marks as the client
    cl = sig[sig.party.eq("client") & sig.from_name.notna() & sig.thread_client.notna()]
    client_people: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for c, fe, fn in zip(cl.thread_client, cl.from_email, cl.from_name):
        w = words(re.sub(r"\(.*?\)", " ", fn))
        if w:
            client_people[c][w[0]].add((addr(fe), w[-1] if len(w) > 1 else ""))
    sig = sig[sig.thread_client.isin(set(eng.client))]
    # same row index in both files (signals.py keeps messages.parquet's); mkey alone repeats across threads
    sig = sig.join(msgs.drop(columns="mkey"), how="left")
    sig["when"] = sig.sent.fillna(sig.logged_date)
    sig = sig[sig.when.notna()]

    # addresses -> staff: Cloudstaff username addresses, plus trusted client-issued addresses
    staff_addr = dict(zip(eng.email, eng.csid))
    roster = load_roster(cache=work / "staff_roster.parquet")
    ok, _ = client_issued_staff(roster)
    staff_addr.update({a: c for a, c in zip(ok.customer_email, ok.csid) if a not in staff_addr})
    addr_of: dict[str, set] = defaultdict(set)
    for a, c in staff_addr.items():
        addr_of[c].add(a)
    # every known Cloudstaff person's names by address, to name account managers and others in a thread
    book: dict[str, tuple[set, str]] = {}
    for r in eng.drop_duplicates("email").itertuples():
        firsts = {w for w in words(r.first)[:1] + [nickname(r.handle)] if w}
        book[r.email] = (firsts, (words(r.last) or [""])[-1])
    for r in roster.itertuples():
        for a in (r.company_email, r.customer_email):
            if isinstance(a, str) and a not in book:
                book[a] = ({w for w in words(r.first)[:1] + [nickname(r.username)] if w}, (words(r.last) or [""])[-1])

    rows = []
    for (th, client), g in sig.groupby(["thread_id", "thread_client"], sort=False):
        # staff taking part anywhere in the thread (for tie-breaks)
        involved = []
        for r in g.itertuples():
            for role, addrs in (("sender", [addr(r.from_email)] if addr(r.from_email) else []),
                                ("recipient", addresses(r.to) + addresses(r.cc))):
                for a in addrs:
                    c = staff_addr.get(a)
                    if c and idx.engaged_ever(client, c):
                        involved.append((r, role, a, c))
        thread_staff = {c for *_, c in involved}
        client_staff = {a for _, _, a, _ in involved}
        others = participants(g, client_staff, book)
        for r, role, a, c in involved:
            rows.append(dict(thread_id=th, mkey=r.mkey, client=client, when=r.when, party=r.party,
                             match=role, kind="address", context="header", written=a, fuzzy=False,
                             status="linked", csid=c, how="address", candidates=c, n_candidates=1,
                             window=idx.window(client, c, r.when) or "outside", snippet=""))
        for r in g.itertuples():
            text = r.own if isinstance(r.own, str) else ""
            if not text:
                continue
            sender = staff_addr.get(addr(r.from_email))
            seen = set()
            for s, e, written, key, cands, match, fuzzy, ctx in find_names(text, client, idx, common):
                csid, how, live = resolve(cands, client, r.when, idx, thread_staff)
                if not live:
                    continue
                status = "linked" if csid else "ambiguous"
                first = key.split()[0]
                if match == "name" and first in others and (csid is None or csid not in thread_staff):
                    # the same first name belongs to someone else in the thread; unless that person has
                    # the candidate's surname (the staffer writing from an address we don't know)
                    same = csid and (idx.person[csid]["last"].split() or [""])[-1] in others[first]
                    if not same:
                        status, csid, how = "participant_clash", None, "clash"
                    else:
                        how = "participant_same_name"
                elif status == "linked" and match == "name" and csid not in thread_staff and first in client_people[client]:
                    # someone on the client's side has this first name (seen anywhere for this client) and
                    # the staffer isn't in this thread: keep the link but mark it
                    mine = addr_of[csid]
                    last = (idx.person[csid]["last"].split() or [""])[-1]
                    if any(a not in mine and l != last for a, l in client_people[client][first]):
                        status = "client_name_clash"
                if csid and csid == sender:
                    continue                          # their own name in their own message
                dedupe = (csid or key, match)
                if dedupe in seen:
                    continue
                seen.add(dedupe)
                rows.append(dict(thread_id=th, mkey=r.mkey, client=client, when=r.when, party=r.party,
                                 match=match, kind=min((k for c, k in cands if c in live), key=RANK.get),
                                 context=ctx, written=written, fuzzy=fuzzy, status=status, csid=csid, how=how,
                                 candidates=";".join(live), n_candidates=len(live),
                                 window=idx.window(client, csid, r.when) if csid else None,
                                 snippet=re.sub(r"\s+", " ", text[max(0, s - 90): e + 90]).strip()))
    out = pd.DataFrame(rows)
    # messages naming 5+ different staff are lists (bonus tables, attendance, rosters)
    nm = out.match.isin(["full_name", "name"])
    many = out[nm].groupby(["thread_id", "mkey"]).written.transform(lambda s: s.str.lower().nunique())
    out.loc[many[many >= 5].index, "context"] = "list"
    out["staff_name"] = out.csid.map(lambda c: idx.person.get(c, {}).get("name") if c else None)
    out["username"] = out.csid.map(lambda c: idx.person.get(c, {}).get("username") if c else None)
    out["candidate_names"] = out.candidates.map(
        lambda s: "; ".join(f"{idx.person[c]['name']} ({c})" for c in s.split(";") if c in idx.person))
    return out


def thread_level(m: pd.DataFrame) -> pd.DataFrame:
    """One row per thread x linked staff member. client_contact: the staffer is linked in 20+ of the
    client's threads and at least 20% of them, i.e. a placed staffer acting as the client's coordinator
    (addressed in most threads) rather than someone being discussed."""
    l = m[m.status.eq("linked")]
    t = (l.groupby(["thread_id", "client", "csid", "staff_name", "username"])
          .agg(messages=("mkey", "nunique"), first=("when", "min"), last=("when", "max"),
               sender=("match", lambda s: (s == "sender").sum()),
               recipient=("match", lambda s: (s == "recipient").sum()),
               mentioned=("match", lambda s: s.isin(["full_name", "name"]).sum()),
               in_list_only=("context", lambda s: s[s.ne("header")].eq("list").all() and s.ne("header").any()))
          .reset_index())
    per = t.groupby(["client", "csid"]).thread_id.transform("nunique")
    tot = t.client.map(t.groupby("client").thread_id.nunique())
    t["client_contact"] = (per >= 20) & (per >= 0.2 * tot)
    return t


LINKED_STRATA = ["name_unique", "full_name", "name_tiebreak", "fuzzy"]


def name_strata(m: pd.DataFrame) -> pd.DataFrame:
    """Name matches (not address matches) with the review stratum: linked by type and how resolved, or the
    reason it was left unlinked (ambiguous, client_name_clash, participant_clash)."""
    names = m[m.match.isin(["full_name", "name"])].copy()
    names["stratum"] = np.select(
        [names.status.ne("linked"), names.fuzzy, names.match.eq("full_name"), names.how.eq("unique")],
        [names.status, "fuzzy", "full_name", "name_unique"], default="name_tiebreak")
    return names


def score(m: pd.DataFrame, path: Path) -> None:
    """Hand-check results. Linked strata: precision (share y of y/n). Unlinked strata: the share where leaving
    the name unlinked was right. Each stratum is weighted by its size among all name matches, so the overall
    linked precision applies to every name link. Address matches (sender / recipient) are not sampled."""
    h = pd.read_excel(path, sheet_name="check")
    h["ans"] = h["correct (y/n/unsure)"].astype(str).str.strip().str.lower()
    sizes = name_strata(m).stratum.value_counts()
    done = h[h.ans.isin(["y", "n", "unsure"])]
    print(f"{len(done)} of {len(h)} rows checked ({(done.ans == 'unsure').sum()} unsure)\n")
    rows = []
    for st, g in h.groupby("stratum"):
        d = g[g.ans.isin(["y", "n"])]
        rows.append({"stratum": st, "kind": "linked" if st in LINKED_STRATA else "left unlinked",
                     "population": int(sizes.get(st, 0)), "sampled": len(g), "checked": len(d),
                     "unsure": int(g.ans.eq("unsure").sum()), "right": int(d.ans.eq("y").sum()),
                     "share_right": d.ans.eq("y").mean() if len(d) else np.nan})
    t = pd.DataFrame(rows).sort_values(["kind", "population"], ascending=[True, False])
    print(t.to_string(index=False, float_format=lambda x: f"{x:.1%}"))
    lk = t[(t.kind == "linked") & (t.checked > 0)]
    if len(lk):
        cover = lk.population.sum() / sizes.reindex(LINKED_STRATA).sum()
        p = (lk.share_right * lk.population).sum() / lk.population.sum()
        print(f"\nname-link precision, weighted by stratum size: {p:.1%} (strata checked cover {cover:.0%} of name links)")
    else:
        print("\nno linked rows checked yet: name-link precision unknown")
    notes = done[done.note.notna() & done.note.astype(str).str.strip().ne("")]
    if len(notes):
        print("\nnotes:\n" + notes[["stratum", "ans", "written", "staff_name", "note"]].to_string(index=False))


def review_sample(m: pd.DataFrame, n: int, path: Path) -> None:
    """Rows to hand-check: name links by type and how they were resolved, plus ambiguous and clash rows."""
    names = name_strata(m)
    per = max(1, n // names.stratum.nunique())
    s = pd.concat([g.sample(min(len(g), per), random_state=7) for _, g in names.groupby("stratum")])
    s = s[["stratum", "client", "when", "party", "context", "written", "snippet", "status", "how",
           "staff_name", "username", "csid", "candidate_names", "thread_id", "mkey"]].copy()
    s.insert(0, "correct (y/n/unsure)", "")
    s.insert(1, "note", "")
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        s.to_excel(xw, sheet_name="check", index=False)
        ws = xw.sheets["check"]
        for col, width in zip("ABCDEFGHIJKLMNOPQ", [12, 20, 16, 14, 11, 12, 10, 18, 70, 17, 15, 24, 16, 11, 50, 10, 30]):
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "C2"
    print(f"review sample: {len(s)} rows -> {path}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True, help="pipeline dir (threads/, signals/, staff_roster.parquet)")
    ap.add_argument("--engagement", type=Path, default=ENGAGEMENT_XLSX)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--sample", type=int, default=0, help="rows in the hand-check workbook (0 = none)")
    ap.add_argument("--sample-only", action="store_true", help="only rebuild the hand-check workbook")
    ap.add_argument("--score", action="store_true", help="score the filled hand-check workbook")
    a = ap.parse_args()
    out = a.out or a.work / "staff_mentions"
    out.mkdir(parents=True, exist_ok=True)
    if a.score:
        score(pd.read_parquet(out / "staff_mentions.parquet"), REVIEW_XLSX)
        return
    if a.sample_only:
        review_sample(pd.read_parquet(out / "staff_mentions.parquet"), a.sample or 240, REVIEW_XLSX)
        return
    m = run(a.work, a.engagement)
    m.to_parquet(out / "staff_mentions.parquet")
    t = thread_level(m)
    t.to_parquet(out / "thread_staff.parquet")

    print(f"{len(m):,} matches in {m.thread_id.nunique():,} threads")
    print(pd.crosstab(m.match, m.status, margins=True).to_string())
    nm = m[m.match.isin(["full_name", "name"])]
    print("\nname matches by how resolved:\n" + nm.how.value_counts().to_string())
    print(f"fuzzy: {nm.fuzzy.sum():,}; in greeting/thanks lines: {(nm.context == 'greeting').mean():.0%}")
    print(f"\nthread x staff links: {len(t):,} ({t.thread_id.nunique():,} threads, {t.csid.nunique():,} staff); "
          f"mentioned by name only (never sender/recipient): {((t.mentioned > 0) & (t.sender + t.recipient == 0)).sum():,}")
    cc = t[t.client_contact].drop_duplicates(["client", "csid"])
    print(f"client-contact staff (coordinators): {len(cc):,} at {cc.client.nunique():,} clients, "
          f"{t.client_contact.sum():,} thread links; links from lists only: {t.in_list_only.sum():,}")
    if a.sample:
        review_sample(m, a.sample, REVIEW_XLSX)


if __name__ == "__main__":
    main()
