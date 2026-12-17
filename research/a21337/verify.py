"""逐日对照最终研究组合，并用独立的单仓回放抽查大网格。"""

import numpy as np
import pandas as pd
from numba import set_num_threads
from .common import OUT, TAGS, TAPES, folder, load, assets, dump
from .graph import graph
from .replay import Replay, stats, models, verify_single


def independent(rows, eligible):
    """不调用批量排名核，独立复核 fit2026 两侧每日选股，含没有下单的日期。"""
    out = []
    for x, ok in zip(rows, eligible):
        v = x.astype(float)
        r, r5 = v[:, 0], v[:, 2]
        z = (
            ok
            & (v[:, 7] >= 0.7)
            & (v[:, 8] > 2)
            & (r < 9.8)
            & np.isfinite(v[:, [2, 4, 5, 9]]).all(axis=1)
        )
        a = (
            z
            & (v[:, 25] >= 0.5)
            & (v[:, 28] > 0)
            & (v[:, 29] > 0)
            & (v[:, 33] >= 0.5)
            & (r > 3)
            & (v[:, 5] > 1)
            & (v[:, 6] > 0.65)
            & (v[:, 12] > 0)
            & (v[:, 19] < 12)
        )
        b = (
            z
            & (v[:, 7] >= 2)
            & (v[:, 8] >= 3)
            & (v[:, 28] > 0)
            & (v[:, 33] >= 0.5)
            & (r > 3.5)
            & (v[:, 6] > 0.65)
            & (v[:, 9] > 1.1)
            & (v[:, 15] > 0)
            & (v[:, 12] > 1)
            & (v[:, 19] < 10)
        )
        sa = (
            2 * v[:, 6]
            + np.minimum(4, v[:, 9])
            + 0.35 * v[:, 5]
            + 2 * v[:, 25]
            + v[:, 33]
            + 0.2 * v[:, 28]
        )
        sb = (
            -r5
            + 0.75 * r
            + v[:, 6]
            + np.nan_to_num(v[:, 30])
            + 0.20 * np.nan_to_num(v[:, 32])
        )
        out.append(
            [
                int(np.argmax(np.where(filt, score, -np.inf))) if filt.any() else -1
                for filt, score in ((a, sa), (b, sb))
            ]
        )
    return np.array(out).T


def check_graph(tag, sim):
    a = assets(tag)
    p = a.p
    before = np.r_[np.nan, p.market[1:] / p.market[:-1] - 1]
    r = np.where(p.available, 100 * (p.ret - before[:, None]), np.nan)
    edges = load(tag, "neighbors")
    rho = load(tag, "rho")
    for i in np.linspace(0, len(sim.days) - 1, 12, dtype=int):
        end = a.begin + i
        # 截到 T-1 后重算整天全池图，未来行完全不传入。
        result, score = graph(r[:end][-40:])
        assert np.array_equal(edges[i], result)
        assert np.allclose(rho[i], score, atol=1.0e-6)
        for j in np.flatnonzero(result[:, 0] >= 0)[::137]:
            h = int(result[j, 0])
            x, y = r[end - 40 : end, [j, h]].T
            good = np.isfinite(x + y)
            assert good.sum() >= 32 and j in result[h]
            assert abs(np.corrcoef(x[good], y[good])[0, 1] - score[j, 0]) < 1.0e-6


def audit_grid(tag, sim):
    rng = np.random.default_rng(20261217)
    checks = 0
    for table, last in (
        [("full", ""), ("train", "20241231")] if tag == "recent" else [("early", "")]
    ):
        data = load(tag, table)
        for _ in range(80):
            ref = [int(rng.integers(size)) for size in data.shape[:-1]]
            d, _ = sim.run({"yes": ref}, until=last)
            verify_single(stats(d), data[tuple(ref)])
            checks += 1
    return checks


def report(sim, model):
    spec = models()[model]
    assert spec == dict(
        switch="站上20日线≥50%",
        yes=[2903, 33, 0, 136],
        no=[1277, 11, 0, 230 if model == "fit2026" else 226],
    )
    assert np.array_equal(
        independent(sim.features, sim.eligible), sim.picks[[2903, 1277]]
    )
    market = pd.read_csv(folder("recent") / "market.csv")
    assert np.array_equal(sim.gates[33], (market.score >= 70) & (market["count"] >= 80))
    assert np.array_equal(
        sim.gates[11], (market.market_vol > 1.1) & (market.advance > 0.5)
    )
    daily, trades = sim.run(spec)
    old = pd.read_parquet(TAPES / "recent/features.parquet", columns=["j", "intra"])
    present = np.zeros_like(sim.valid)
    present[old.intra, old.j] = True
    name = pd.read_csv(OUT / "orders_expost_labels.csv", dtype={"signal": str})
    name = name[name.model == model].set_index(["signal", "code"])
    rows = []
    for x in trades.itertuples():
        t = sim.days.index(x.signal)
        j = sim.codes.index(x.code)
        assert sim.eligible[t, j]
        px = sim.raw_open[t + 1, j]
        ref = sim.raw_ref[t + 1, j]
        assert (px < ref) == (x.status == "成交")
        meta = name.loc[(x.signal, x.code)]
        row = dict(
            信号日=x.signal,
            股票代码=x.code,
            分支="逆势领涨" if x.rule == 2903 else "平台突破",
            原优先表有记录=bool(present[t, j]),
            站上20日线比例=market.above20.iloc[t],
            同伴数=x.peer_n,
            平均相关=x.rho,
            同伴涨幅百分点=x.peer_pct,
            研究概念=meta.concept,
            研究ETF=meta.etf,
            研究期货=meta.commodity,
            计划日=sim.days[t + 1],
            参考价=ref,
            开盘价=px,
            状态=x.status,
        )
        if x.status == "成交":
            sale = sim.days.index(x.exit)
            decision = sim.days.index(x.trigger)
            assert t + 1 <= decision < sale
            assert not sim.sale[decision + 1 : sale, j].any() and sim.sale[sale, j]
            row.update(
                退出信号=x.trigger,
                原因=x.why,
                平仓日=x.exit,
                平仓开盘价=sim.raw_open[sale, j],
                持有交易日=x.hold,
                全笔收益百分数=100 * x.net,
                买入日开收盘收益百分数=100
                * (sim.mark[t + 1, j] / sim.opening[t + 1, j] - 1),
            )
        row.update(同伴代码=meta.new_peers)
        rows.append(row)
    pd.DataFrame(rows).to_csv(
        OUT / f"{model}_ledger.csv", index=False, encoding="utf-8-sig"
    )
    return stats(daily)


if __name__ == "__main__":
    set_num_threads(10)
    results = {}
    for tag in TAGS:
        sim = Replay(tag)
        check_graph(tag, sim)
        base, _ = sim.benchmark()
        results[tag] = dict(
            graph_dates=12,
            random_combinations=audit_grid(tag, sim),
            baseline=stats(base),
        )
        if tag == "recent":
            for model in ("fit2026", "tuned2026"):
                results[tag][model] = report(sim, model)
        print(tag, results[tag], flush=True)
    dump(OUT / "checks.json", results)
