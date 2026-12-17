"""全股池风险、成交、复权及局部群特征。不读取旧概念归属或旧提案作选股输入。"""

import argparse
import time
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import set_num_threads

from engine.a21337_peer import (
    local_groups as local_groups,
    peer_features as peer_features,
)
from .common import assets, OLD, TAPES, folder, load, save, dump

NAMES = (
    "r1 r3 r5 r10 r20 body loc amount price vol5 vol10 vol20 ma5 ma10 ma20 "
    "high10 high20 low10 low20 prev5 prev10 prev20 votes gap "
    "n strength stable core g1 g3 g5 g10 g20 breadth lead dispersion"
).split()


def tape(a, tag):
    from research.p01.business_grid.discovery import (
        month_shuffle as ms,
        actions,
        past_actions,
        labels,
    )

    p = a.p
    s = slice(a.begin, a.stop)
    path = TAPES / tag
    z = np.load(path / "execution.npz", allow_pickle=False)
    base = np.load(OLD / "announced/basis" / tag / "base.npz", allow_pickle=False)
    assert np.array_equal(p.days[s], z["days"]) and np.array_equal(p.codes, z["codes"])
    assert np.array_equal(p.days, base["days"]) and np.array_equal(
        p.codes, base["codes"]
    )
    assert all(
        c[:3] in ("600", "601", "603", "605", "000", "001", "002", "003")
        for c in p.codes
    )
    close, pre = ms.eligibility(a)[1]  # 原 A21337 regular2，含可知立案和解禁
    valid = p.available & p.bounded & ~p.halted & p.seasoned & np.isfinite(p.ret)
    eligible = valid & ~a.risk.all & ~close
    with (
        patch.object(labels, "START", p.days[a.begin]),
        patch.object(labels, "END", p.days[a.stop - 1]),
        patch.object(
            actions, "SWAPS", past_actions.SWAPS if tag == "past" else actions.SWAPS
        ),
        patch.object(p, "valid", base["valid"] & ~base["open"]),
    ):
        q = labels.quotes(p)
        book = actions.settle(p, q)
    gap = np.where(~a.risk.morning & ~pre & q.buy, q.gap, np.inf)
    # 仅用于审计。旧表缺记录的股票仍由全量盘口和上述规则生成交易事件。
    v = pd.read_parquet(path / "features.parquet", columns=["t", "j", "regular2"])
    i, j = v.t.to_numpy(int), v.j.to_numpy(int)
    assert np.array_equal((~(a.risk.all | close))[i, j], v.regular2)
    t = np.minimum(i + 1, a.stop - 1)
    ok = (i < a.stop - 1) & ~base["close"][i, j] & (gap[t, j] < 1100)
    assert np.array_equal(ok, z["regular"][1])
    assert np.allclose(book.opening[s], z["opening"], equal_nan=True)
    assert np.allclose(book.mark[s], z["mark"], equal_nan=True)
    assert np.array_equal(load(tag, "graph_days"), z["days"])
    assert np.array_equal(load(tag, "graph_codes"), z["codes"])
    sell = np.ascontiguousarray(
        book.quotes.offers[a.begin : a.stop + 1] - a.begin, dtype="i2"
    )
    # 退市清算可在持仓触发前发生。不得把后续无买入许可的记录当作正常买入。
    save(
        tag,
        valid=valid[s],
        eligible=eligible[s],
        opening=book.opening[s],
        mark=book.mark[s],
        gap=gap[s],
        offers=sell,
        sale=book.sale[s],
        raw_open=p.open[s],
        raw_ref=p.pre_close[s],
    )
    a.market.to_csv(folder(tag) / "market.csv", index=False)
    return dict(
        eligible=int(eligible[s].sum()),
        checked=int(len(i)),
        valid=int(valid[s].sum()),
        days=a.stop - a.begin,
        codes=len(p.codes),
        close_mismatch=0,
        open_mismatch=0,
    )


def build(tag):
    from research.p01.business_grid.discovery.factors import lag, roll, ratio

    start = time.perf_counter()
    a = assets(tag)
    p = a.p
    stats = tape(a, tag)
    print(tag, stats, flush=True)
    if tag == "recent":
        from research.p01.verify_online import PRICE

        with np.load(PRICE, allow_pickle=False) as source:
            assert np.array_equal(source["days"], p.days) and np.array_equal(
                source["codes"], p.codes
            )
            lo = source["low"] * p.factor
    else:
        lo = p.low * p.factor
    px, hi = p.adj, p.high * p.factor
    feat = np.full((a.stop - a.begin, len(p.codes), len(NAMES)), np.nan, dtype="f4")

    def add(name, x):
        feat[:, :, NAMES.index(name)] = x[a.begin : a.stop]

    with np.errstate(invalid="ignore", divide="ignore"):
        add("r1", p.pct)
        for w in (3, 5, 10, 20):
            add("r" + str(w), ratio(px, lag(px, w)))
        add("body", ratio(px, p.aopen))
        add("loc", np.where(hi - lo > 1e-10, (px - lo) / (hi - lo), 0.5))
        add("amount", p.amount / 100000.0)
        add("price", p.close)
        for w in (5, 10, 20):
            add("vol" + str(w), p.amount / roll(p.amount, w))
            add("ma" + str(w), ratio(px, roll(px, w)))
            add("prev" + str(w), ratio(lag(px), lag(px, w)))
            if w != 5:
                add("high" + str(w), ratio(px, roll(hi, w, "max")))
                add("low" + str(w), ratio(px, roll(lo, w, "min")))
        add(
            "votes",
            sum(
                (ratio(lag(px), lag(px, w)) < -6.25).astype("i2")
                for w in (8, 9, 10, 11)
            ),
        )
        add("gap", ratio(p.open, p.pre_close))
    feat[~np.isfinite(feat)] = np.nan
    assert NAMES[24] == "n" and NAMES[28] == "g1" and NAMES[35] == "dispersion"
    mem, info = local_groups(load(tag, "neighbors"), load(tag, "rho"))
    assert not (mem == np.arange(len(p.codes))[None, :, None]).any()
    assert not (mem[:, :, 1] >= 0).all()
    feat[:, :, 24:28] = info
    valid = load(tag, "valid")
    peer_features(feat, mem, valid)
    assert np.all((feat[:, :, 33] <= 1) | np.isnan(feat[:, :, 33]))
    save(tag, features=feat, members=mem)
    eligible = load(tag, "eligible")
    stats.update(
        grouped=int((eligible & np.isfinite(feat[:, :, 28])).sum()),
        core=int((eligible & (info[:, :, 3] > 0)).sum()),
        stable=int((eligible & (info[:, :, 2] >= 0.5)).sum()),
    )
    dump(folder(tag) / "panel.json", dict(**stats, fields=NAMES))
    print(tag, stats, round(time.perf_counter() - start, 1), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("tags", nargs="*", default=["recent", "past"])
    set_num_threads(10)
    for name in cli.parse_args().tags:
        build(name)
