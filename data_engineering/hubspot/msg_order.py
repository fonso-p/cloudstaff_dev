"""Order a thread's messages oldest first, using reply links before times.

Each logged HubSpot email lists its messages newest first: the message at pos i replies to the one quoted
at pos i+1. Those links say "B came after A" with no time zone involved. The newest message of each logged
email has only a date (the export has no time of day), so times alone misplace about a quarter of these
links. Here the links are hard constraints, and times (UTC, or the start of the day for a date-only
message) only decide among messages the links leave free, e.g. two replies to the same email.

A date-only message never sorts before a message it replies to. When the links contradict each other (a
few threads quote both ways), the earliest remaining message is taken and the rest continue.
"""
from __future__ import annotations

import heapq
from pathlib import Path

_LINKS: dict[str, dict] = {}
# shown after a time that is earlier than a message placed above it (the reply links outrank that time)
REORDERED = " (placed by reply order)"


def reply_links(pipeline: Path) -> dict:
    """mkey -> set of mkeys it replies to (directly below it in some logged email), from copies.parquet."""
    key = str(pipeline)
    if key not in _LINKS:
        import pandas as pd
        cp = pd.read_parquet(Path(pipeline) / "threads" / "copies.parquet", columns=["row", "pos", "mkey"])
        cp = cp.sort_values(["row", "pos"])
        older = cp.groupby("row").mkey.shift(-1)
        p = pd.DataFrame({"newer": cp.mkey, "older": older}).dropna()
        p = p[p.newer != p.older].drop_duplicates()
        links: dict = {}
        for n, o in zip(p.newer, p.older):
            links.setdefault(n, set()).add(o)
        _LINKS[key] = links
    return _LINKS[key]


def order(keys: list, t: list, date_only: list, links: dict) -> list[int]:
    """Positions of the messages, oldest first.
    keys: mkey per message (None when unknown); t: sort time in ns per message (UTC, or the start of its day
    for a date-only message; None when unknown); date_only: True where t is only a day; links: reply_links()."""
    n = len(keys)
    pos: dict = {}
    for i, k in enumerate(keys):
        if k is not None:
            pos.setdefault(k, []).append(i)
    parents = [set() for _ in range(n)]
    for i, k in enumerate(keys):
        for o in links.get(k, ()) if k is not None else ():
            for j in pos.get(o, ()):
                if j != i:
                    parents[i].add(j)
    children = [[] for _ in range(n)]
    for i in range(n):
        for j in parents[i]:
            children[j].append(i)
    waiting = [len(p) for p in parents]
    base = [(-1 if x is None else x) for x in t]
    eff = list(base)
    heap = [(eff[i], i) for i in range(n) if waiting[i] == 0]
    heapq.heapify(heap)
    done = [False] * n
    out: list[int] = []
    while len(out) < n:
        if not heap:  # a cycle: take the earliest remaining message
            i = min((i for i in range(n) if not done[i]), key=lambda i: (eff[i], i))
            waiting[i] = 0
            heapq.heappush(heap, (eff[i], i))
        _, i = heapq.heappop(heap)
        if done[i]:
            continue
        done[i] = True
        out.append(i)
        for c in children[i]:
            if done[c]:
                continue
            if date_only[c] or t[c] is None:   # no time of its own: not before what it replies to
                eff[c] = max(eff[c], eff[i])
            waiting[c] -= 1
            if waiting[c] == 0:
                heapq.heappush(heap, (eff[c], c))
    return out


def day_ns(when: str) -> int | None:
    """Start of the day in a digest `when` string ("2026-03-01 ..."), in ns, or None."""
    import pandas as pd
    try:
        return pd.Timestamp((when or "")[:10]).value
    except ValueError:
        return None


def sort_digest(msgs: list[dict], links: dict) -> list[dict]:
    """Sort a digest's messages (each with `_key` mkey and optional `_t` UTC ns, both removed here),
    separately before and after the "[... N not shown]" marker (the message with an empty `from`)."""
    def part(ms: list[dict]) -> list[dict]:
        keys, t, d = [], [], []
        for m in ms:
            keys.append(m.pop("_key", None))
            u = m.pop("_t", None)
            if u is None:
                t.append(day_ns(m.get("when", "")))
                d.append(True)
            else:
                t.append(u)
                d.append(False)
        out, latest = [], None
        for i in order(keys, t, d, links):
            if not d[i] and t[i] is not None:
                if latest is not None and t[i] < latest:
                    ms[i]["when"] = (ms[i].get("when") or "") + REORDERED
                latest = t[i] if latest is None else max(latest, t[i])
            out.append(ms[i])
        return out
    cut = next((j for j, m in enumerate(msgs) if not m.get("from")), None)
    if cut is None:
        return part(msgs)
    return part(msgs[:cut]) + [msgs[cut]] + part(msgs[cut + 1:])


def links_broken(keys: list, links: dict) -> tuple[int, int]:
    """(reply links among these messages, links where the reply comes first) for an ordered list of mkeys."""
    at = {}
    for i, k in enumerate(keys):
        at.setdefault(k, i)
    total = bad = 0
    for i, k in enumerate(keys):
        for o in links.get(k, ()):
            if o in at and o != k:
                total += 1
                bad += at[o] > i
    return total, bad
