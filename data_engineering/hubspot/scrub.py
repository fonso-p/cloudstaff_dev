"""Scrub personal data from thread digests before they go to an LLM (in-session agents or the API).

Two layers:
  1. regex: email addresses, URLs and bare web domains, phone numbers, Philippine government IDs
     (TIN, SSS, PhilHealth, Pag-IBIG), card and bank-account-like numbers
  2. known names: everyone who appears in an email header (From/To/Cc display names and addresses)
     plus MyStaff client names and Cloudstaff account managers / BDMs. Full names are replaced
     anywhere; first names, surnames and Cloudstaff handles ("AnnaF") only inside threads where that
     person takes part, so common first names ("Joy", "Grace") are not replaced everywhere.

People become stable placeholders by side: <CS_PERSON_12>, <CLIENT_PERSON_7>, <EXT_PERSON_3>; client
companies become <CLIENT_COMPANY> (the thread's own client) or <COMPANY>. The same person keeps the same
placeholder across threads, so the model can still follow who wrote to whom. The placeholder -> person
mapping is written locally (people.parquet) and never sent anywhere.

    python scrub.py --threads <dir> --signals <dir> --batches <in_dir> --out <out_dir> [--check]

--batches is a folder of digest JSONL (thread_sample.py format: th, client, subjects, messages[{when, from,
text}]). Writes scrubbed copies with the same file names, people.parquet, and with --check a leak report:
what regexes still find, and person names spaCy's NER still finds in the scrubbed text.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from cloudstaff_dev.common.company_keys import name_key  # noqa: E402
from clients import CLOUDSTAFF, domain_map, load_clients  # noqa: E402

# ---------------------------------------------------------------- layer 1: regex
EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"<?(?:https?://|www\.)[^\s<>\"']+>?", re.I)
DOMAIN = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|io|co|biz|info|law|tech|ph|au|nz|uk|us|ca)(?:\.[a-z]{2})?\b", re.I)
PHONE = re.compile(r"(?<![\w/])(?:\+?\(?\d{1,4}\)?[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?){2,4}\d{3,4}(?![\w/])")
GOV_ID = re.compile(
    r"\b(?:\d{3}-\d{3}-\d{3}(?:-\d{3,5})?"          # TIN
    r"|\d{2}-\d{7}-\d"                                # SSS
    r"|\d{2}-\d{9}-\d"                                # PhilHealth
    r"|\d{4}-\d{4}-\d{4})\b"                          # Pag-IBIG / card-like groups
)
LONG_NUMBER = re.compile(r"\b\d[\d -]{11,22}\d\b")     # card / bank account-like digit runs
DATE_LIKE = re.compile(r"^\s*\d{1,4}[./-]\d{1,2}[./-]\d{1,4}\s*$")
TIME_LIKE = re.compile(r"\d{1,2}:\d{2}")


def _phone_ok(m: re.Match) -> bool:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if len(digits) < 8 or len(digits) > 15 or DATE_LIKE.match(s) or TIME_LIKE.search(s):
        return False
    return not re.fullmatch(r"(19|20)\d{2}", digits[:4]) or len(digits) >= 10


def regex_scrub(t: str) -> str:
    t = URL.sub("<URL>", t)
    t = EMAIL.sub("<EMAIL>", t)
    t = GOV_ID.sub("<ID_NUMBER>", t)
    t = re.sub(r"\+\s?\d[\d\s().-]{7,18}\d", "<PHONE>", t)   # international numbers first
    t = PHONE.sub(lambda m: "<PHONE>" if _phone_ok(m) else m.group(0), t)
    t = LONG_NUMBER.sub("<ACCOUNT_NUMBER>", t)
    t = DOMAIN.sub("<DOMAIN>", t)
    return t


# ---------------------------------------------------------------- layer 2: names
STOP = {  # tokens never treated as a name on their own
    "team", "hi", "hello", "dear", "thanks", "thank", "regards", "best", "kind", "cheers", "the", "and", "for", "from",
    "client", "staff", "cloudstaff", "admin", "accounts", "account", "payroll", "support", "billing", "finance", "hr",
    "info", "sales", "manager", "director", "operations", "recruitment", "team", "group", "office", "service",
    "services", "it", "pty", "ltd", "llc", "inc", "mr", "mrs", "ms", "miss", "dr", "sir", "madam", "po", "ma", "am",
    "will", "may", "june", "april", "august", "mark", "grace", "joy", "hope", "faith", "rose", "ray", "art", "bill",
    "frank", "jack", "max", "victor", "don", "sunny", "summer", "dawn", "chase", "hunter", "ivy", "lily", "pearl",
    "noreply", "no", "reply", "notifications", "mailer", "daemon", "do", "not",
    # greetings, sign-offs and team / function words that appear in display names ("Attendance Team")
    "hey", "good", "morning", "afternoon", "evening", "greetings", "please", "welcome", "legal", "attendance",
    "growth", "partner", "success", "customer", "talent", "acquisition", "people", "culture", "clinic", "helpdesk",
    "desk", "tech", "facilities", "onboarding", "offboarding", "notification", "alert", "alerts", "digest",
    "portal", "system", "systems", "online", "global", "solutions", "consulting", "academy", "elevate", "now",
}
HANDLE = re.compile(r"\(\s*([A-Za-z][A-Za-z0-9]{2,})\s*\)")


def _tokens(name: str) -> list[str]:
    name = HANDLE.sub(" ", name or "")
    name = re.sub(r"[<\[].*?[>\]]|\S+@\S+", " ", name)
    return [w for w in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’.-]*", name) if len(w.strip(".")) > 1]


class Scrubber:
    def __init__(self, msgs: pd.DataFrame, clients: pd.DataFrame, common_words: set[str] | None = None,
                 ner: bool = True):
        """msgs: messages.parquet rows (thread_id, from_email, from_name, to, cc).
        common_words: words seen often in lower case in the corpus; never treated as a name on their own."""
        self.common = (common_words or set()) | STOP
        self.cs_nicknames: dict[str, str] = {}         # Cloudstaff handle / nickname (lower) -> placeholder
        self.nlp = None
        if ner:
            import spacy
            self.nlp = spacy.load("en_core_web_sm", disable=["lemmatizer", "parser", "tagger", "attribute_ruler"])
        self.person_id: dict[str, str] = {}            # email (or name key) -> placeholder
        self.side_count: Counter = Counter()
        self.full_names: dict[str, str] = {}           # "first last" (lower) -> placeholder
        self.short_names: dict[str, set] = defaultdict(set)  # placeholder -> {first, last, handle, local part}
        self.thread_people: dict[int, set] = defaultdict(set)
        emails = pd.concat([msgs.from_email, msgs.to.fillna("").str.split(";").explode(),
                            msgs.cc.fillna("").str.split(";").explode()]).dropna()
        doms = emails[emails.str.contains("@")].str.split("@").str[-1].str.lower().unique()
        dm = domain_map(pd.Series(doms), clients)
        self.client_doms = set(dm.email_domain)

        for th, fe, fn, to, cc in zip(msgs.thread_id, msgs.from_email, msgs.from_name, msgs.to, msgs.cc):
            if isinstance(fe, str) or isinstance(fn, str):
                p = self._person(fe if isinstance(fe, str) else None, fn if isinstance(fn, str) else "")
                if p:
                    self.thread_people[int(th)].add(p)
            to = to if isinstance(to, str) else ""
            cc = cc if isinstance(cc, str) else ""
            for addr in to.split(";") + cc.split(";"):
                if "@" in addr:
                    p = self._person(addr.strip().lower(), "")
                    if p:
                        self.thread_people[int(th)].add(p)
        # Cloudstaff account managers / BDMs from MyStaff
        for col_n, col_e in (("account_manager_name", "account_manager_email"),
                             ("current_business_development_manager_name", "current_business_development_manager_email"),
                             ("virtual_account_manager_name", "virtual_account_manager_email")):
            for n, e in clients[[col_n, col_e]].dropna(subset=[col_n]).drop_duplicates().itertuples(index=False):
                self._person(e.lower() if isinstance(e, str) else None, n)
        # client companies: full and core names, longest first
        names = set()
        for c in pd.concat([clients.client_name, clients.trading_name]).dropna():
            k = name_key(c)
            if len(k) >= 4 and k not in STOP:
                names.add(k)
        self.company_keys = sorted(names, key=len, reverse=True)
        self.client_names = clients.drop_duplicates("shortcode").set_index("shortcode").client_name

    def _side(self, email: str | None) -> str:
        if not email:
            return "EXT"
        d = email.split("@")[-1]
        if d in CLOUDSTAFF:
            return "CS"
        return "CLIENT" if d in self.client_doms else "EXT"

    def _person(self, email: str | None, name: str) -> str | None:
        toks = _tokens(name)
        local = email.split("@")[0] if email else ""
        if not toks and local:
            parts = [p for p in re.split(r"[._-]+", local) if p.isalpha() and len(p) > 1]
            toks = [p.capitalize() for p in parts] if len(parts) >= 2 else []
        key = email or (" ".join(t.lower() for t in toks) if len(toks) >= 2 else None)
        if not key or (email and re.match(r"(no-?reply|notifications?|mailer-daemon|postmaster|info|admin|accounts?|billing|payroll|support|hr|sales)@", email)):
            return None
        if key not in self.person_id:
            side = self._side(email)
            self.side_count[side] += 1
            self.person_id[key] = f"<{side}_PERSON_{self.side_count[side]}>"
        pid = self.person_id[key]
        toks = [t for t in toks if t.lower() not in STOP]     # "Cloudstaff Legal" is a mailbox, not a person
        if not toks:
            return None
        if len(toks) >= 2:
            self.full_names.setdefault(" ".join(t.lower() for t in toks), pid)
            self.full_names.setdefault(f"{toks[0].lower()} {toks[-1].lower()}", pid)
        for t in toks:
            if t.lower() not in self.common and len(t) >= 3:
                self.short_names[pid].add(t.lower())
        h = HANDLE.search(name or "")
        handle = h.group(1) if h else (local if pid.startswith("<CS_") and local.isalpha() else "")
        if handle and handle.lower() not in self.common and handle.lower() not in {"mystaff", "cloudstaff"}:
            self.short_names[pid].add(handle.lower())
            if pid.startswith("<CS_"):
                # Cloudstaff handles are nickname + surname initial(s): JazzyB -> Jazzy, EmmsR -> Emms
                self.cs_nicknames.setdefault(handle.lower(), pid)
                nick = re.sub(r"[A-Z]{1,2}$", "", handle) if re.search(r"[a-z][A-Z]{1,2}$", handle) else ""
                if len(nick) >= 3 and nick.lower() not in self.common:
                    self.cs_nicknames.setdefault(nick.lower(), pid)
        if local and local.isalnum() and len(local) >= 4 and local.lower() not in self.common:
            self.short_names[pid].add(local.lower())
        return pid

    # --------------------------------------------------------- apply
    def scrub_text(self, t: str, th: int | None = None, client: str | None = None) -> str:
        if not t:
            return t
        # emails of known people -> their placeholder (before the generic regex)
        t = EMAIL.sub(lambda m: self.person_id.get(m.group(0).lower().rstrip("."), m.group(0)), t)
        t = regex_scrub(t)
        # full names anywhere: scan capitalised word runs
        def full(m: re.Match) -> str:
            words = m.group(0).split()
            lw = [w.lower().strip(".,") for w in words]
            for n in (3, 2):
                for i in range(len(lw) - n + 1):
                    k = " ".join(lw[i:i + n])
                    if k in self.full_names:
                        return " ".join(words[:i] + [self.full_names[k]] + words[i + n:])
            return m.group(0)
        t = re.sub(r"[A-ZÀ-Ý][\w'’-]+(?:\s+\(?[A-Z][\w'’-]+\)?){1,3}", full, t)
        # single names / handles of this thread's participants
        if th is not None:
            alias = {}
            for pid in self.thread_people.get(int(th), ()):
                for s in self.short_names.get(pid, ()):
                    alias.setdefault(s, pid)
            if alias:
                pat = re.compile(r"(?<![\w<])(" + "|".join(sorted(map(re.escape, alias), key=len, reverse=True)) + r")(?![\w>])", re.I)
                t = pat.sub(lambda m: alias[m.group(1).lower()] if (m.group(1)[0].isupper() or len(m.group(1)) >= 5) else m.group(1), t)
        # Cloudstaff handles and nicknames in every thread (staff are referred to across threads)
        if self.cs_nicknames:
            if not hasattr(self, "_cs_pat"):
                self._cs_pat = re.compile(r"(?<![\w<])(" + "|".join(sorted(map(re.escape, self.cs_nicknames), key=len, reverse=True)) + r")(?![\w>])", re.I)
            t = self._cs_pat.sub(lambda m: self.cs_nicknames[m.group(1).lower()] if m.group(1)[0].isupper() else m.group(1), t)
        # company names
        own = name_key(self.client_names.get(client, "")) if client else ""
        low = t.lower()
        for k in self.company_keys:
            if k in low:
                tok = "<CLIENT_COMPANY>" if k == own else "<COMPANY>"
                pat = r"(?<![\w<])" + r"\W+".join(map(re.escape, k.split())) + r"(?![\w>])"
                if " " in k:
                    t = re.sub(pat, tok, t, flags=re.I)
                elif k not in self.common and len(k) >= 5:
                    # one-word names ("Built", "Thread"): capitalised use only, never a common word
                    t = re.sub(pat, lambda m: tok if m.group(0)[0].isupper() else m.group(0), t, flags=re.I)
                low = t.lower()
        t = re.sub(r"(<[A-Z_]+_\d+>)(\s+\1)+", r"\1", t)     # "<P_1> <P_1>" (first + last name) -> one
        # last layer: remaining person names found by spaCy NER
        if self.nlp is not None and len(t) > 3:
            doc = self.nlp(t[:20000])
            for e in reversed([e for e in doc.ents if e.label_ == "PERSON"]):
                txt = e.text.strip()
                if "<" in txt or ">" in txt or not txt[:1].isupper() or txt.isupper() or txt.lower() in self.common                         or all(w.lower() in self.common for w in txt.split()):
                    continue
                t = t[:e.start_char] + "<PERSON>" + t[e.end_char:]
        return t

    def scrub_thread(self, d: dict, client_code: str | None = None) -> dict:
        th = d.get("th")
        out = dict(d)
        out["client"] = "<CLIENT_COMPANY>"
        out["subjects"] = self.scrub_text(d.get("subjects", ""), th, client_code)
        out["messages"] = [{"when": m.get("when", ""), "from": self.scrub_text(m.get("from", ""), th, client_code),
                            "text": self.scrub_text(m.get("text", ""), th, client_code)} for m in d.get("messages", [])]
        return out

    def mapping(self) -> pd.DataFrame:
        return pd.DataFrame([{"placeholder": v, "key": k} for k, v in self.person_id.items()])


# ---------------------------------------------------------------- leak check
def leak_report(texts: list[str], scrubber: Scrubber, sample_out: Path | None = None) -> None:
    import spacy

    nlp = spacy.load("en_core_web_sm", disable=["lemmatizer"])
    counts = Counter()
    persons = Counter()
    known_left = Counter()
    first_names = {s for v in scrubber.short_names.values() for s in v if s.isalpha()}
    for t in texts:
        counts["emails"] += len(EMAIL.findall(t))
        counts["urls"] += len(URL.findall(t))
        counts["phones"] += sum(1 for m in PHONE.finditer(t) if _phone_ok(m))
        for w in re.findall(r"\b[A-Z][a-z]{2,}\b", t):
            if w.lower() in first_names and w.lower() not in scrubber.common:
                known_left[w] += 1
    for doc in nlp.pipe((t[:5000] for t in texts), batch_size=64):
        for e in doc.ents:
            if e.label_ == "PERSON" and "<" not in e.text and "PERSON_" not in e.text and len(e.text) > 2:
                persons[e.text.strip()] += 1
    print("left after scrubbing:", dict(counts))
    print(f"spaCy PERSON entities left: {sum(persons.values()):,} mentions, {len(persons):,} distinct")
    print("  most common:", persons.most_common(30))
    print(f"known first names/surnames of ANY header person left (other threads' people): {sum(known_left.values()):,}")
    print("  most common:", known_left.most_common(30))
    if sample_out:
        pd.DataFrame(persons.most_common(), columns=["text", "mentions"]).to_csv(sample_out, index=False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=Path, required=True, help="threads.py output dir (messages.parquet)")
    ap.add_argument("--signals", type=Path, required=True, help="signals.py output dir (thread client)")
    ap.add_argument("--batches", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--no-ner", action="store_true", help="skip the spaCy person-name layer")
    args = ap.parse_args()
    msgs = pd.read_parquet(args.threads / "messages.parquet", columns=["thread_id", "from_email", "from_name", "to", "cc"])
    th_client = pd.read_parquet(args.signals / "thread_summary.parquet", columns=["thread_id", "client"]).set_index("thread_id").client
    own = pd.read_parquet(args.signals / "message_signals.parquet", columns=["own"]).own.dropna()
    own = own.sample(min(len(own), 60000), random_state=1)
    # a word is "common" (not a name on its own) when it is used in lower case at least as often as
    # capitalised; addresses and links are removed first so "john@..." does not count as lower case
    lower, cap = Counter(), Counter()
    for t in own:
        t = EMAIL.sub(" ", URL.sub(" ", t))
        lower.update(re.findall(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])", t))
        cap.update(w.lower() for w in re.findall(r"(?<![A-Za-z])[A-Z][a-z]{2,}(?![A-Za-z])", t))
    # lower case in at least 1 of 5 uses: names almost never appear in lower case, ordinary words often do
    common = {w for w, n in lower.items() if n >= 25 and n >= 0.2 * cap[w]}
    sc = Scrubber(msgs, load_clients(), common_words=common, ner=not args.no_ner)
    args.out.mkdir(parents=True, exist_ok=True)
    before, after = [], []
    for p in sorted(args.batches.glob("*.jsonl")):
        with open(args.out / p.name, "w", encoding="utf-8") as f:
            for line in open(p, encoding="utf-8"):
                d = json.loads(line)
                s = sc.scrub_thread(d, th_client.get(d.get("th")))
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
                before += [m["text"] for m in d["messages"]]
                after += [m["text"] for m in s["messages"]]
    sc.mapping().to_parquet(args.out / "people.parquet")
    print(f"scrubbed {len(after):,} messages; {len(sc.person_id):,} known people "
          f"({dict(sc.side_count)}), {len(sc.company_keys):,} company names")
    if args.check:
        print("\nBEFORE scrubbing:")
        leak_report(before, sc)
        print("\nAFTER scrubbing:")
        leak_report(after, sc, args.out / "leak_persons.csv")


if __name__ == "__main__":
    main()
