"""Find Cloudstaff emails pasted into a client's message without a reply header.

A client sometimes copies a Cloudstaff email into their own ("See below from Sam, ...") instead of
replying, so there is no "From: ... Sent: ..." header for threads.py to split on and the Cloudstaff words
end up inside the client's message. A pasted block is recognised as:
  a greeting line ("Hi Alex,") ... up to a Cloudstaff signature: a short line holding an @cloudstaff.com
  address, with a short name-like line in the 4 lines above it (the signer)
and runs on through the rest of that signature (short lines, links, phones, logos).

    blocks(text)       -> [(start, end)] character spans of pasted Cloudstaff emails
    mark_pasted(text)  -> the text with each block between "[Pasted Cloudstaff email ...]" markers
    drop_pasted(text)  -> the text without the blocks (the sender's own words only)

Only apply this to messages from non-Cloudstaff senders.
"""
from __future__ import annotations

import re

CS_ADDR = re.compile(r"[\w.+'-]+@cloudstaff\.com\b", re.I)
GREETING = re.compile(r"^[\s>*]*(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening|day))\b[^\n]{0,50}$", re.I)
LINKISH = re.compile(r"https?://|www\.|@|\[image|\[cid:|\d{3}[\s.-]?\d{3,4}", re.I)
GREET_WORD = r"^[\s>*]*(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening|day))\b"
QUOTE_HEAD = re.compile(r"\b(?:wrote|schrieb|schreef|a écrit|escribió|scritto)\b|작성|寫道|主旨|^\s*(?:from|sent|von|de)\s*:", re.I)
MEETING = re.compile(r"join (?:zoom|microsoft teams|google meet)|invitation from google calendar|meeting id:", re.I)
LABELS = {"e", "email", "mail", "mailto", "w", "m", "p", "t"}
START = "[Pasted Cloudstaff email, not written by this sender:]"
# a whole message with a Cloudstaff signature under a non-Cloudstaff sender: a forward through a client
# mailbox or group, or staff writing from an address the roster doesn't know
START_TOP = "[This text carries a Cloudstaff signature: probably written by Cloudstaff or its staff, whatever the sender label says:]"
END_TOP = "[End of Cloudstaff-signed text]"
END = "[End of pasted Cloudstaff email]"


def _words(line: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ'’.|-]+", line)


def _signer_line(line: str) -> bool:
    """A short line that could be a name or job title in a signature (not a greeting)."""
    w = _words(line)
    return not GREETING.match(line) and 1 <= len(w) <= 6 and not LINKISH.search(line) and sum(x[:1].isupper() for x in w) >= max(1, len(w) - 1)


def _sig_line(line: str) -> bool:
    """A line that can belong to a signature block: blank, short, or a link / phone / address / logo."""
    s = line.strip()
    return not s or len(_words(s)) <= 8 or bool(LINKISH.search(s)) or "cloudstaff" in s.lower()


def blocks(text: str) -> list[tuple[int, int]]:
    if not text or "cloudstaff.com" not in text.lower():
        return []
    lines = text.splitlines(keepends=True)
    off = [0]
    for ln in lines:
        off.append(off[-1] + len(ln))
    out, done_to = [], 0
    for i, ln in enumerate(lines):
        if i < done_to or not CS_ADDR.search(ln):
            continue
        # the address line itself is short: "scottw@cloudstaff.com", "E: jane@cloudstaff.com | M: ..."
        if len(_words(CS_ADDR.sub(" ", ln))) > 5:
            continue
        # and starts with the address, or a label before it; a name before it ("Jo (JoD) Dela Paz<mailto:
        # jod@...>") is a calendar invite's guest list, not a signature
        lead = ln[: CS_ADDR.search(ln).start()].lower()
        if set(re.findall(r"[a-z]+", lead)) - LABELS:
            continue
        if not any(_signer_line(lines[k]) for k in range(max(done_to, i - 4), i)):
            continue
        # a quote header ("On Mon ... <x@cloudstaff.com> wrote:", "... schrieb", "...님이 작성:") is not a signature
        if any(QUOTE_HEAD.search(lines[k]) for k in range(max(0, i - 1), min(len(lines), i + 2))):
            continue
        j = next((k for k in range(i - 1, max(done_to, i - 120) - 1, -1) if GREETING.match(lines[k])), None)
        if j is None:
            continue
        # a greeting to the signer ("Hello Ben" above Ben's signature) is the other side writing to them
        first = (re.findall(r"[a-z]+", re.sub(GREET_WORD, "", lines[j].lower(), count=1)) or [""])[0]
        signer = (CS_ADDR.search(ln).group(0).split("@")[0] + " " + " ".join(lines[max(done_to, i - 4): i])).lower()
        if len(first) >= 3 and first in signer:
            continue
        k = i + 1
        while k < len(lines) and _sig_line(lines[k]):
            k += 1
        if MEETING.search(text[off[j]: off[k]]):
            continue
        out.append((off[j], off[k]))
        done_to = k
    return out


def mark_pasted(text: str) -> tuple[str, int]:
    """(text with markers around each pasted block, number of blocks)."""
    b = blocks(text)
    for s, e in reversed(b):
        a, z = (START_TOP, END_TOP) if not text[:s].strip() else (START, END)
        text = f"{text[:s]}{a}\n{text[s:e].rstrip()}\n{z}\n{text[e:]}"
    return text, len(b)


def drop_pasted(text: str) -> str:
    for s, e in reversed(blocks(text)):
        text = text[:s] + text[e:]
    return text
