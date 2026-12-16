"""早样本只按可用口径独立寻参。多重跨年按每年当日持仓市值结转。"""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit
from . import (
    prior_features as pf,
    gross_sweep as gs,
    gross_verify,
    exits,
    sweep,
    labels,
    actions,
    past_actions,
    tradepack,
    manual,
    assessment,
)
from .common import init, table
from ..settings import OUT, require


SWAPS = actions.SWAPS
DEST = pf.DIR / "gross"
EXITS = exits.grid
QUOTES = labels.quotes
CUDA = gs.source
ORDER = gs.OBJ


def restrict_grid():
    data = EXITS()
    return data[data.protect.eq(0)].reset_index(drop=True)


def align():
    markets = [
        i
        for i, k in enumerate(pf.FULL_MARKET(pf.assets().market)[0])
        if k in pf.AVAILABLE
    ]
    index = np.flatnonzero(EXITS().protect.eq(0).to_numpy()).tolist()
    return markets, index


def padded(p):
    q = QUOTES(p)
    q.gap = np.vstack([q.gap, np.full((1, len(p.codes)), np.inf)])
    return q


def cuts(a):
    d = np.array(a.p.days)
    return np.array(
        [d.searchsorted(f"{year}1231", side="right") - 1 for year in range(2017, 2021)],
        np.int32,
    )


@njit(cache=True)
def yearly(events, opening, mark, sales, id_table, cuts, side):
    out = np.ones((len(events) * 4, 4), np.float64)
    out[:, 3] = 0.0
    for i in range(len(events)):
        last = 0
        for s in range(id_table.shape[1]):
            last = max(last, sales[id_table[i, s]])
        for y in range(4):
            d = cuts[y]
            if events[i, 0] < d < last:
                out[i * 4 + y, :] = exits.trade_values(
                    events[i], d + 1, opening, mark, d + 1, side
                )
    return out


@njit(cache=True)
def assess(future, sell, params):
    ids, sales, curves, marks, cuts, when, lookup, rest, ref, first = params
    cash = peak = 1.0
    dd = 0.0
    n = w = before = 0
    few = 10**6
    e = future[0]
    score = np.full(14, -1.0, np.float64)
    for y in range(5):
        day = cuts[y] if y < 4 else len(future) - 1
        while e >= 0:
            loc = ids[e, sell]
            d = sales[loc]
            if d > day:
                break
            a = curves[loc]
            dd = max(dd, a[3], 1 - cash * a[1] / peak)
            peak = max(peak, cash * a[2])
            cash *= a[0]
            if d < len(future) - 1:
                w += int(a[0] > 1 + 1e-12)
                n += 1
            e = future[d] if cash > 0 else -1
        end = cash
        loss = dd
        if e >= 0 and when[e] < day:
            cut = marks[4 * e + y]
            loss = max(loss, cut[3], 1 - cash * cut[1] / peak)
            end *= cut[0]
        few = min(few, n - before)
        if n >= 12 * (1 + y) and few >= 4 and w * 5 >= 3 * n and loss <= 0.20 + 1e-12:
            score[y] = end
        if y in (2, 3):
            score[y + 3] = end
        before = n
    if n and w * 20 >= 13 * n and dd <= 0.15 + 1e-12:
        score[7] = cash
    score[8] = cash
    score[9] = cash
    return score, np.array([n > 0, 0, 0, 0, 0, 0, 1], np.int32)


@njit(cache=True)
def best(row, gate, cap, level, data):
    future = tradepack.next_entries(row, level, gate, cap)
    scores = np.full(14, -1.0, np.float64)
    winners = np.full(14, -1, np.int32)
    counts = np.zeros(7, np.int32)
    for sell in range(data[0].shape[1]):
        x, items = assess(future, sell, data)
        counts += items
        for i in range(14):
            if x[i] > scores[i]:
                scores[i] = x[i]
                winners[i] = sell
    return scores, winners, counts


def source():
    raw = CUDA()
    require(raw.count(b"piece=marks[e]") == 1, "早期跨年索引已变化")
    return raw.replace(b"piece=marks[e]", b"piece=marks[e*4+y]")


def control(*_):
    # 早年无线上同口径成分，不把后期基准混入早期选参。所有相对对照的目标为空。
    return SimpleNamespace(
        vector=np.array([1e100, 1.0, 1.0, 1e100, 1.0, 1.0, 1e100, 1.0], np.float64)
    )


def entries(mode, scope, kind):
    require(kind == "prior" and scope == "all", "早期方案目录不符")
    return pf.ENTRIES / scope / mode


@contextmanager
def activate():
    require(
        not any(v[1] <= pf.LAST for v in SWAPS.values())
        and all(pf.FIRST <= v[1] <= pf.LAST for v in past_actions.SWAPS.values()),
        "换股结算时段错位",
    )
    with (
        pf.early(),
        patch.object(labels, "START", pf.FIRST),
        patch.object(labels, "END", pf.LAST),
        patch.object(manual, "OUT", pf.STORE),
        patch.object(manual, "PRICE", pf.STORE / "bounds.npz"),
        patch.object(exits, "grid", restrict_grid),
        patch.object(labels, "quotes", padded),
        patch.object(actions, "SWAPS", past_actions.SWAPS),
        patch.object(actions, "CASH", {}),
        patch.object(tradepack, "annual_cuts", cuts),
        patch.object(tradepack, "boundary", yearly),
        patch.object(gs, "source", source),
        patch.object(gs, "assess", assess),
        gs.activate(control=control, query=entries, folder=DEST),
        patch.object(assessment, "winner", best),
    ):
        original = sweep.config

        def config(z, src):
            return sha256(
                original(z, src).encode()
                + Path(__file__).read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()

        with patch.object(sweep, "config", config):
            yield


def year_name(s):
    if s.endswith(("22", "23", "24", "25", "26")):
        return s[:-2] + str(int(s[-2:]) - 5)
    return s


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["sweep", "check"])
    c.add_argument("--modes", nargs="+", choices=pf.ELIGIBLE, default=pf.ELIGIBLE)
    c.add_argument("--limit", type=int, default=0)
    c.add_argument("--sample", type=int, default=140)
    c.add_argument("--batch", type=int, default=128)
    opt = c.parse_args()
    opt.kind = "prior"
    opt.pool = "all"
    opt.backend = "gpu"
    init()
    a = pf.assets()
    table(pf.STORE / "concepts.csv", pd.read_csv(OUT / "concepts.csv"))
    m = pf.FULL_MARKET(a.market)[0]
    ids = np.flatnonzero(EXITS().protect.eq(0).to_numpy())
    table(
        DEST / "market_map.csv",
        pd.DataFrame(
            {"name": pf.AVAILABLE, "after": [m.index(k) for k in pf.AVAILABLE]}
        ),
    )
    table(DEST / "exit_map.csv", pd.DataFrame({"after": ids}))
    with activate():
        ac = manual.Account(a) if opt.task == "check" else None
        for mode in opt.modes:
            if opt.task == "sweep":
                sweep.run(a, mode, opt)
            else:
                folder = DEST / "sweeps/all/prior" / mode
                gross_verify.attach(
                    a,
                    ac,
                    mode,
                    opt.pool,
                    opt.kind,
                    folder,
                    entries(mode, "all", "prior"),
                    opt.sample,
                    first=2017,
                )
                values = pd.read_csv(folder / "report.csv")
                values = values[~values.objective.isin(["same_dd"])].copy()
                values["objective"] = values.objective.map(year_name)
                table(folder / "chronology.csv", values)


if __name__ == "__main__":
    main()
