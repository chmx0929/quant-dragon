"""严格同群对照。波段、角色和概念在信号日锁定，仅让交集成员参与排序、强弱、退出。"""

import argparse
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import events, audit, design, peers, receipts
from .settings import OUT, check, csv, require

# 对候选重新选择最强合格概念后，再锁定观察范围。强组是额外的硬门槛。
PARENTS = {
    "joint_fin_inside": "joint_fin",
    "joint_fin_confirmed": "joint_fin_peer",
    "joint_fin_inside_strong": "joint_fin",
    "joint_fin_confirmed_strong": "joint_fin_peer",
}
DEST = OUT / "inside"


def witnesses(a, reg, q, state, both):
    raw = a.df.loc[q.index]
    member = np.load(OUT / "members.npy")
    rows = []
    for i, (r, v) in enumerate(zip(raw.itertuples(), q.itertuples(), strict=True)):
        require(
            1 <= r.t - reg.times[v.wave] == v.age <= 120 and member[v.k, r.j],
            "时点或概念异常",
        )
        names = set()
        for place, j in enumerate(reg.cols[v.wave]):
            if j < 0:
                break
            if (
                j == r.j
                or not member[v.k, j]
                or not state[r.t, j]
                or reg.invalid[r.t, j] >= reg.times[v.wave]
            ):
                continue
            require(j not in names, "同伴重复")
            names.add(j)
            rows.append(
                (
                    i,
                    r.Index,
                    v.wave,
                    v.k,
                    v.period,
                    r.day,
                    j,
                    a.p.codes[j],
                    reg.mask[v.wave, place],
                    a.p.ret[r.t, j],
                )
            )
        require(len(names) == v.other_n, "同概念同伴计数偏离")
    d = pd.DataFrame(
        rows,
        columns=[
            "slot",
            "rid",
            "wave",
            "k",
            "period",
            "day",
            "j",
            "code",
            "mask",
            "move",
        ],
    )
    if both:
        e = pd.read_parquet(OUT / "financial_evidence.parquet")
        d = receipts.ranked(e, d)
        d = d[d.is_main | d.is_front].copy()
    counts = d.groupby("slot").size().reindex(range(len(q)), fill_value=0).to_numpy()
    expected = q.confirmed_peer_count if both else q.other_n
    require((counts > 0).all() and np.array_equal(expected, counts), "独立同伴证据不符")
    return d.sort_values(["slot", "j"]).reset_index(drop=True)


def prepare(a, source):
    p, book = a.p, a.book
    both = source == "joint_fin_peer"
    reg = peers.registry(p, peers.waves_for(p, a.base, book))
    state = peers.group.prices(p)
    q = events.universe(a, source).sort_index()
    signals = a.df.loc[q.index, ["t", "j"]].to_numpy(dtype=np.int32)
    times = reg.times[q.wave.to_numpy()]
    w = witnesses(a, reg, q, state, both)
    position = w.groupby("slot").cumcount().to_numpy()
    cols = np.full((len(q), max(position) + 1), -1, np.int32)
    masks = np.zeros_like(cols, np.int16)
    cols[w.slot, position] = w.j
    masks[w.slot, position] = w["mask"]
    rel = a.obs.rel[q.index].copy()
    require(np.array_equal(rel[:, 0], q.wave.to_numpy()), "锁定波段偏离")
    rel[:, 0] = np.arange(len(q))
    strength, minimum = peers.BOOKS[book][-2:]
    flags, flow = peers.group.behavior(
        signals, rel, cols, masks, times, reg.invalid, state, p.ret, minimum, 0.01
    )
    if book != "base":
        peers.tune_flags(
            signals,
            rel,
            flags,
            cols,
            masks,
            times,
            reg.invalid,
            state,
            p.ret,
            strength,
            minimum,
            0.6,
            0.01,
        )
    independent = w.groupby("slot").move.agg(["size", "mean"])
    up = w.move.gt(1e-10).groupby(w.slot).sum()
    strong = (
        (independent["size"] >= strength)
        & (up * 5 >= independent["size"] * 3)
        & (independent["mean"] >= 0.01 - 1e-10)
    )
    require(
        np.array_equal(strong, (flags[:, 0] & 16384) > 0)
        and np.array_equal(independent["size"], flow[:, 0, 4]),
        "交集强度复核失败",
    )
    require(
        np.allclose(independent["mean"], flow[:, 0, 10], atol=1e-12, rtol=0),
        "交集涨幅偏差",
    )
    q["other_n"] = independent["size"].to_numpy()
    q["other"] = w.groupby("slot").code.first().to_numpy()
    q["intersection_return"] = independent["mean"].to_numpy()
    q["intersection_up"] = up.to_numpy()
    q["intersection_strong"] = strong.to_numpy()
    root = DEST / f"{book}_{source}"
    root.mkdir(parents=True, exist_ok=True)
    w.to_parquet(root / "members.parquet", index=False)
    q.to_parquet(root / "chosen.parquet")
    np.savez_compressed(
        root / "roles.npz", rid=q.index.to_numpy(), flags=flags, flow=flow
    )
    return len(q), len(w), int(strong.sum())


@contextmanager
def activate(a, mode):
    """只给研究进程临时设置同群范围，不写正式角色或共享行情。"""
    if mode not in PARENTS:
        yield
        return
    source = PARENTS[mode]
    root = DEST / f"{a.book}_{source}"
    q = pd.read_parquet(root / "chosen.parquet")
    saved = a.obs
    with np.load(root / "roles.npz") as r:
        require(
            np.array_equal(r["rid"], q.index)
            and np.array_equal(q.wave, saved.rel[q.index, 0]),
            "交集波段错位",
        )
        flags, flow = saved.flags.copy(), saved.flow.copy()
        flags[q.index] = r["flags"]
        flow[q.index] = r["flow"]
    if mode.endswith("_strong"):
        q = q[q.intersection_strong]
    default = events.universe

    def scoped(owner, key):
        return q.copy() if owner is a and key == mode else default(owner, key)

    a.obs = SimpleNamespace(rel=saved.rel, flags=flags, flow=flow)
    try:
        with patch.object(events, "universe", scoped):
            yield
    finally:
        a.obs = saved


def tape(a, mode, stock=True):
    with activate(a, mode):
        return events.tape(a, mode, stock=stock)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--books", nargs="+", choices=list(peers.BOOKS), default=list(peers.BOOKS)
    )
    opt = ap.parse_args()
    check()
    a = events.assets()
    rows = []
    for book in opt.books:
        events.with_book(a, book)
        for source in dict.fromkeys(PARENTS.values()):
            print(book, source, prepare(a, source), flush=True)
        for mode in PARENTS:
            x = tape(a, mode)
            h, o = audit.trace(x)
            wide = tape(a, mode, stock=True)
            hw, ow = audit.trace(wide, design.BUY0, design.SELL0)
            require(
                np.allclose(h.nav, hw.nav, atol=1e-10, rtol=0)
                and o.signal.equals(ow.signal),
                "同群原参数需要一致",
            )
            rows.append(
                dict(
                    book=book,
                    mode=mode,
                    signals=len(wide.df),
                    pool=len(x.df),
                    strong=int(x.df.intersection_strong.sum()),
                    **audit.summary(h, o),
                )
            )
            csv(f"inside/{book}_{mode}_orders.csv", o)
            csv(f"inside/{book}_{mode}_nav.csv", h)
    data = pd.DataFrame(rows)
    csv("inside_fixed.csv", data)
    print(
        data[["book", "mode", "signals", "strong", "n", "win", "equity", "dd"]]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
