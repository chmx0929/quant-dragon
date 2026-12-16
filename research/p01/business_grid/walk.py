"""年度扩展窗口，每一次截断后重新选择整张固定个股条件的买卖参数表。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import audit, design, events, inside, kernel, replay, risk_view, search
from .attribution import CORE
from .settings import OUT, SIDE, check, require

ROOT = OUT / "walk"


@njit(cache=True, parallel=True)
def score(nxt, dates, ids, curves, begin, stop, min_count):
    """只使用截断后的交易表。最后一笔未卖出按收盘估值，不能算作平仓。"""
    best = np.full(len(nxt), -1.0)
    choices = np.full(len(nxt), -1, np.int32)
    closed = np.zeros(len(nxt), np.int32)
    admissible = np.zeros(len(nxt), np.int32)
    for r in prange(len(nxt)):
        top = -1.0
        k = -1
        nmax = passed = 0
        for s in range(dates.shape[1]):
            e = nxt[r, 0]
            nav = 1.0
            n = 0
            while e >= 0:
                end = dates[e, s]
                nav *= curves[ids[e, s], 0]
                n += int(end < stop)
                e = nxt[r, end - begin]
            if n >= min_count:
                passed += 1
                if nav > top:
                    top, k, nmax = nav, s, n
        best[r] = top
        choices[r] = k
        closed[r] = nmax
        admissible[r] = passed
    return best, choices, closed, admissible


def prefix(paths, exits, eids, x, stop):
    a = x.a
    z = paths[:, : stop - a.begin + 1].copy()
    # 截断时仍在等确认、等开盘的信号不能按之后的开盘成交。
    enter = x.signals[eids // 3, 0] + 1 + eids % 3
    eligible = np.r_[enter < stop, False]
    z[~eligible[z]] = -1
    require((z[:, -1] == -1).all(), "年末终止位置异常")
    used = np.unique(z)
    used = used[used >= 0]
    require(len(used) > 0 and np.all(enter[used] < stop), "截断后无有效买入")
    remap = np.full(len(eids) + 1, -1, np.int32)
    remap[used] = np.arange(len(used), dtype=np.int32)
    z = remap[z]
    dates = np.minimum(exits[used], stop).astype(np.int16)
    # 只在同一前缀中再次去重，保留最早坐标。
    reduced, bi, _ = kernel.unique_rows([z])
    sidx, si, _ = kernel.unique_rows([np.ascontiguousarray(dates.T)])
    dates = np.ascontiguousarray(sidx.T)
    ids, curves = kernel.table(
        dates,
        eids[used],
        x.signals,
        a.p.mark,
        a.p.aopen,
        SIDE,
        stop,
        np.array([stop - 1, stop - 1], np.int32),
        a.begin,
    )
    return (reduced, dates, ids, curves), bi, si


def train(x, mode, b, s, scenario):
    tic = perf_counter()
    a = x.a
    comp, bi, _, si, _ = kernel.compress(x, b, s)
    # kernel.compress 的可成交事件由买方路径子集升序生成。
    raw = events.paths(b[bi], x.buy_args, a.begin)
    eids = np.unique(raw)[1:]
    require(
        len(eids) == comp[1].shape[0] and np.array_equal(np.r_[eids, -1][comp[0]], raw),
        "跨年事件映射有误",
    )
    results = []
    for year in range(2023, 2027):
        stop = next(i for i, d in enumerate(a.p.days) if d.startswith(str(year)))
        count = (40 * (year - 2022) + 2) // 3
        block, ib, isell = prefix(comp[0], comp[1], eids, x, stop)
        best, sel, n, passed = score(*block, a.begin, stop, count)
        k = int(best.argmax())
        require(best[k] > 0 and sel[k] >= 0, "无可选参数")
        buy = int(bi[ib[k]])
        sell = int(si[isell[sel[k]]])
        h, o = audit.trace(x, b[buy], s[sell], until=stop)
        z = audit.summary(h, o)
        require(abs(z["equity"] - best[k]) < 1e-9 and z["n"] == n[k], "前缀账户不符")
        if year == 2025:
            control = (
                search.GRID if scenario == "standard" else risk_view.ROOT / scenario
            )
            winners = (
                pd.read_csv(control / f"strategy_base_{mode}" / "winners.csv")
                .set_index("choice")
                .loc["train"]
            )
            require(
                int(winners.buy_id) == buy
                and int(winners.sell_id) == sell
                and abs(winners.train - best[k]) < 1e-9,
                "2024 年末前段选择不一致",
            )
        results.append(
            dict(
                scenario=scenario,
                mode=mode,
                test_year=year,
                threshold=count,
                through=h.day.iloc[-1],
                buy_id=buy,
                sell_id=sell,
                n=int(n[k]),
                train=best[k],
                dd=z["dd"],
                win=z["win"],
                eligible_paths=int(passed.sum()),
                b_paths=len(ib),
                s_paths=len(isell),
            )
        )
        print(
            scenario,
            mode,
            year,
            buy,
            sell,
            round(best[k], 5),
            round(perf_counter() - tic, 1),
            flush=True,
        )
    return results


def replay_annual(x, year, source, buy, sell, folder):
    a = x.a
    days = [i for i in range(a.begin, a.stop) if a.p.days[i].startswith(str(year))]
    h, o = audit.trace(x, buy, sell, start=days[0], until=days[-1] + 1)
    dest = folder / source / x.mode / str(year)
    replay.persist(dest, "nav", h)
    replay.persist(dest, "orders", o)
    return h, o


def one(a, scenario, b, s):
    folder = ROOT / scenario
    tapes = {m: inside.tape(a, m, stock=False) for m in CORE}
    records = []
    for mode, x in tapes.items():
        records.extend(train(x, mode, b, s, scenario))
    training = pd.DataFrame(records)
    replay.persist(folder, "training", training)
    rows = []
    bank = {}
    for source in ("fixed", *CORE):
        for dest, x in tapes.items():
            paths = []
            for yr in range(2023, 2027):
                if source == "fixed":
                    buy, sell = design.BUY0, design.SELL0
                else:
                    param = training[
                        (training["mode"] == source) & (training.test_year == yr)
                    ].iloc[0]
                    buy, sell = b[param.buy_id], s[param.sell_id]
                h, o = replay_annual(x, yr, source, buy, sell, folder)
                stat = audit.summary(h, o)
                rows.append(
                    dict(scenario=scenario, source=source, mode=dest, year=yr, **stat)
                )
                paths.append(
                    pd.Series(
                        h.nav.to_numpy() * (paths[-1].iloc[-1] if paths else 1.0),
                        index=h.day.to_numpy(),
                    )
                )
            bank[source + "_" + dest] = pd.concat(paths)
    data = pd.DataFrame(rows)
    paths = pd.DataFrame(bank)
    replay.persist(folder, "yearly", data)
    replay.persist(folder, "paths", paths.rename_axis("day").reset_index())
    summary = []
    for (src, m), q in data.groupby(["source", "mode"]):
        vals = paths[src + "_" + m].to_numpy()
        require(abs(vals[-1] - q.equity.prod()) < 1e-8, "分年连乘异常")
        summary.append(
            dict(
                scenario=scenario,
                source=src,
                mode=m,
                equity=vals[-1],
                dd=(1 - vals / np.maximum.accumulate(np.r_[1.0, vals])[1:]).max(),
                n=q.n.sum(),
                win=q.w.sum() / max(1, q.n.sum()),
                w=q.w.sum(),
                positive_years=(q.equity > 1.0).sum(),
                ends_open=int(q.outstanding.sum()),
                **{str(r.year): r.equity - 1 for r in q.itertuples()},
            )
        )
    t = pd.DataFrame(summary)
    replay.persist(folder, "summary", t)
    print(
        t[(t.source == t["mode"]) | (t.source == "fixed")]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--scenarios",
        nargs="+",
        choices=("standard", *risk_view.SCENARIOS),
        default=("standard",),
    )
    args = cli.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    b, s = design.grid("strategy")
    for name in args.scenarios:
        if name == "standard":
            one(a, name, b, s)
        else:
            cuts = pd.read_csv(risk_view.ROOT / "cuts.csv")
            with risk_view.restricted(
                cuts.loc[cuts.scenario == name, "rid"].to_numpy()
            ):
                one(a, name, b, s)


if __name__ == "__main__":
    main()
