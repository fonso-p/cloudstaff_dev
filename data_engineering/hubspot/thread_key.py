"""Stable thread keys, so labels survive a rebuild of the threads (a new export, or 2021-2026 threaded together).

`thread_id` (threads.py) is a running number: it changes whenever the input changes. `thread_key` is derived
from the thread's content instead. threads.py links two logged emails when they share a message *and* a
subject, through union-find nodes `<mkey>|<normalised subject>`. A node belongs to exactly one thread, so
the thread's smallest linkable node names it uniquely:

    thread_key = "t" + sha256(min linkable node)[:16]                     key_source = "message"

A thread with no linkable message (only short or template messages) falls back to its smallest export row
number plus smallest mkey, so that key is NOT stable across exports (key_source = "row").
A source with its own thread ids (a future API feed) can pass them as native_thread_id (key_source = "native").

The key stays the same when the thread is rebuilt from the same emails. When more emails join it (for
example a 2025 email that the 2026 thread replies to), the smallest node can change: use `map` to carry
labels across, which matches threads through shared mkeys rather than through the key.

    python thread_key.py build --threads <dir> --meta <email.parquet>
        writes <dir>/thread_keys.parquet (thread_id, thread_key, key_source, link_nodes)
    python thread_key.py map --old <threads dir> --new <threads dir> --out <thread_id_map.parquet> [--rows-match]
        old thread_id -> new thread_id / thread_key, by the share of the old thread's messages (text part of the
        mkey) found in the new one; --rows-match (same export only) also matches threads by their logged rows
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from threads import norm_subject  # noqa: E402

ROW_KEY = re.compile(r"\|row\d+_\d+$")   # mkey of a message too short to fingerprint (threads.py)


def h(s: str) -> str:
    return "t" + hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def keys(copies: pd.DataFrame, row_subject: pd.Series, native: pd.Series | None = None) -> pd.DataFrame:
    """copies: row, thread_id, mkey, template (threads/copies.parquet). row_subject: row -> logged subject.
    native: optional row -> native thread id."""
    c = copies[["row", "thread_id", "mkey", "template"]].copy()
    c["linkable"] = ~c.mkey.str.contains(ROW_KEY) & ~c.template.astype(bool)
    c["node"] = c.mkey + "|" + c.row.map(row_subject).map(norm_subject).fillna("")
    lk = c[c.linkable]
    node = lk.groupby("thread_id").node.min()
    nodes = lk.groupby("thread_id").node.nunique()
    out = pd.DataFrame({"thread_id": sorted(c.thread_id.unique())}).set_index("thread_id")
    out["thread_key"] = node.map(h)
    out["key_source"] = pd.Series("message", index=node.index)
    rest = out.thread_key.isna()
    # every logged row belongs to one thread, so its smallest row makes the fallback unique (template mkeys
    # are shared by many threads)
    fb = c[c.thread_id.isin(out.index[rest])].groupby("thread_id").agg(r=("row", "min"), m=("mkey", "min"))
    out.loc[rest, "thread_key"] = [h(f"row|{r}|{m}") for r, m in zip(fb.r, fb.m)]
    out.loc[rest, "key_source"] = "row"
    if native is not None:
        nt = c.assign(n=c.row.map(native)).dropna(subset=["n"]).groupby("thread_id").n.min()
        out.loc[nt.index, "thread_key"] = nt.astype(str).map(lambda x: h("native|" + x))
        out.loc[nt.index, "key_source"] = "native"
    out["link_nodes"] = nodes.reindex(out.index).fillna(0).astype("int32")
    dup = out.thread_key.duplicated(keep=False)
    if dup.any():
        raise ValueError(f"{dup.sum()} threads share a thread_key: {out[dup].head().to_dict()}")
    return out.reset_index()


def build(args) -> None:
    copies = pd.read_parquet(args.threads / "copies.parquet", columns=["row", "thread_id", "mkey", "template"])
    subj = pd.read_parquet(args.meta, columns=["row", "email_subject"]).set_index("row").email_subject
    k = keys(copies, subj)
    k.to_parquet(args.threads / "thread_keys.parquet")
    print(f"{len(k):,} threads: {k.key_source.value_counts().to_dict()} -> {args.threads / 'thread_keys.parquet'}")


def mapping(args) -> None:
    """Each old thread goes to the new thread holding most of its messages (linkable ones only: row-number keys
    differ between exports). First on the full mkey; old threads with no full-mkey match then on the text part
    of the mkey (md5 of the normalised text): a newest message with no quoted copy gets its sender from a later
    email, so with more (or less) data around it its mkey can change from "external|<hash>" to
    "<address>|<hash>". share = that new thread's part of the old thread's linkable messages; n_new_threads > 1
    means the old thread's messages are spread over several new threads (a split, or a shared quoted text)."""
    def load(d: Path) -> pd.DataFrame:
        c = pd.read_parquet(d / "copies.parquet", columns=["thread_id", "mkey", "template"])
        c = c[~c.mkey.str.contains(ROW_KEY) & ~c.template].drop_duplicates(["thread_id", "mkey"])
        c["text"] = c.mkey.str.rsplit("|", n=1).str[1]
        return c[["thread_id", "mkey", "text"]]

    def best_of(old: pd.DataFrame, new: pd.DataFrame, col: str) -> pd.DataFrame:
        o, n = old.drop_duplicates(["thread_id", col]), new.drop_duplicates(["thread_id", col])
        j = o[["thread_id", col]].merge(n[["thread_id", col]], on=col, suffixes=("_old", "_new"))
        cnt = j.groupby(["thread_id_old", "thread_id_new"]).size().rename("shared").reset_index()
        cnt["share"] = cnt.shared / cnt.thread_id_old.map(o.groupby("thread_id").size())
        b = cnt.sort_values(["thread_id_old", "shared"], ascending=[True, False]).drop_duplicates("thread_id_old")
        b["n_new_threads"] = b.thread_id_old.map(cnt.groupby("thread_id_old").size())
        b["matched_on"] = col
        return b
    old, new = load(args.old), load(args.new)
    nk = pd.read_parquet(args.new / "thread_keys.parquet").set_index("thread_id").thread_key
    # 0: the same message-based thread_key on both sides (the same smallest link node): exact
    ok = pd.read_parquet(args.old / "thread_keys.parquet")
    ok = ok[ok.key_source == "message"]
    by_key = pd.Series(nk.index, index=nk.values)
    b0 = ok[ok.thread_key.isin(by_key.index)].rename(columns={"thread_id": "thread_id_old"})
    b0 = b0.assign(thread_id_new=b0.thread_key.map(by_key), matched_on="thread_key")[["thread_id_old", "thread_id_new", "matched_on"]]
    rest = old[~old.thread_id.isin(b0.thread_id_old)]
    b1 = best_of(rest, new, "mkey")
    b2 = best_of(rest[~rest.thread_id.isin(b1.thread_id_old)], new, "text")
    best = pd.concat([b0, b1, b2])
    best["thread_key"] = best.thread_id_new.map(nk)
    allold = pd.DataFrame({"thread_id_old": sorted(pd.read_parquet(args.old / "thread_rows.parquet").thread_id.unique())})
    m = allold.merge(best, on="thread_id_old", how="left")
    if args.rows_match:
        # same export on both sides (e.g. 2026 re-threaded inside 2021-2026): the logged rows identify the
        # threads that have no linkable message. Never use this across different exports: rows are renumbered.
        tro = pd.read_parquet(args.old / "thread_rows.parquet")
        trn = pd.read_parquet(args.new / "thread_rows.parquet")
        un = m.thread_key.isna()
        r = tro[tro.thread_id.isin(m.thread_id_old[un])].merge(trn, on="row", suffixes=("_old", "_new"))
        r = r.groupby(["thread_id_old", "thread_id_new"]).size().rename("shared").reset_index() \
            .sort_values(["thread_id_old", "shared"], ascending=[True, False]).drop_duplicates("thread_id_old").set_index("thread_id_old")
        fill = m.thread_id_old.isin(r.index) & un
        m.loc[fill, "thread_id_new"] = m.loc[fill, "thread_id_old"].map(r.thread_id_new)
        m.loc[fill, "thread_key"] = m.loc[fill, "thread_id_new"].map(nk)
        m.loc[fill, "matched_on"] = "row"
    m.to_parquet(args.out)
    print(f"{len(m):,} old threads: {m.thread_key.notna().sum():,} mapped {m.matched_on.value_counts().to_dict()} "
          f"({(m.share == 1).sum():,} with every linkable message found, {(m.n_new_threads > 1).sum():,} split); "
          f"{m.thread_key.isna().sum():,} unmapped -> {args.out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--threads", type=Path, required=True)
    p.add_argument("--meta", type=Path, required=True, help="email.parquet (row, email_subject)")
    p = sub.add_parser("map")
    p.add_argument("--old", type=Path, required=True)
    p.add_argument("--new", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rows-match", action="store_true",
                   help="old and new come from the same export: also match threads by their logged rows")
    a = ap.parse_args()
    {"build": build, "map": mapping}[a.cmd](a)


if __name__ == "__main__":
    main()
