"""重放 参数 扰动、封存候选投票与分时段对照。无外部写入。"""

import math
import numpy as np
import pandas as pd
from .common import OUT, TAPES
from .rules import CAPS, EXITS, AXES
from .replay import Replay, models, periods, stats
from .select import config, metric


def consensus(sim, early_only):
    # 每种形态和群条件一票。只读当前信号日入围提案，不依据次晨开盘是否成交决定替换。
    p = pd.read_csv(OUT / "frozen_families.csv")
    p = p[(p.group > 0) & ((p["sample"] == "pre") if early_only else True)]
    specs = sorted({tuple(config(row)) for _, row in p.iterrows()})
    route = []
    for t in range(len(sim.days)):
        votes = {}
        for rule, market, cap, sell in specs:
            j = sim.picks[rule, t]
            if j < 0 or not sim.gates[market, t]:
                continue
            key = (rule // 576, rule % 24 // 4)
            votes.setdefault(j, {}).setdefault(key, []).append(
                (rule, market, cap, sell)
            )
        if not votes:
            route.append([-1, 0, 0, 0])
            continue
        j = max(
            votes, key=lambda j: (len(votes[j]), len({s for s, g in votes[j]}), -int(j))
        )
        if len(votes[j]) < 3 or len({s for s, g in votes[j]}) < 2:
            route.append([-1, 0, 0, 0])
            continue
        lines = [v[len(v) // 2] for v in votes[j].values()]
        med = np.median([[c, *EXITS[s]] for r, m, c, s in lines], axis=0)

        def distance(line):
            r, m, c, s = line
            return float(
                np.sum(np.abs(med - [c, *EXITS[s]]) / [1, 2, 5, 5, 1, 3])
            ), line

        route.append(min(lines, key=distance))
    return np.array(route, dtype=int)


def perturbations(model):
    yield "base", model
    for side in ("yes", "no"):
        if side not in model:
            continue
        r, m, c, s = model[side]
        for h in range(len(CAPS)):
            if h != c:
                yield side + "_cap_" + str(CAPS[h]), dict(model, **{side: [r, m, h, s]})
        for axis in (1, 2, 3, 4, 5, 6):
            for alt in range(AXES[axis]):
                key = list(np.unravel_index(r, AXES))
                if key[axis] == alt:
                    continue
                key[axis] = alt
                code = int(np.ravel_multi_index(tuple(key), AXES))
                yield side + f"_ax{axis}_{alt}", dict(model, **{side: [code, m, c, s]})
        for h, e in enumerate(EXITS):
            if sum(a != b for a, b in zip(e, EXITS[s])) == 1:
                yield side + f"_sell_{h}", dict(model, **{side: [r, m, c, h]})
    ctrl = model.copy()
    for side in ("yes", "no"):
        if side not in ctrl:
            continue
        r, m, c, s = ctrl[side]
        exit_spec = list(EXITS[s])
        if exit_spec[3] in (1, 3):
            exit_spec[3] = 0
        ctrl[side] = [r - r % 24 // 4 * 4, m, c, EXITS.index(tuple(exit_spec))]
    yield "disable_group", ctrl


def paired_bootstrap(x, y, n=2000):
    """同一日序成块抽样，衡量结果在原区间的波动，不抵消模型搜索偏差。"""
    assert x.day.tolist() == y.day.tolist()
    m = len(x)
    rng = np.random.default_rng(20261217)
    ix = (rng.integers(0, m, (n, math.ceil(m / 20), 1)) + np.arange(20)) % m
    idx = ix.reshape(n, -1)[:, :m]

    def calc(d):
        r = d.nav.to_numpy()
        nav = np.cumprod((r / np.r_[1.0, r[:-1]])[idx], axis=1)
        dd = (1 - nav / np.maximum(1, np.maximum.accumulate(nav, axis=1))).max(axis=1)
        return metric(
            nav[:, -1], dd, d.n.to_numpy()[idx].sum(1), d.w.to_numpy()[idx].sum(1)
        )

    delta = calc(x) - calc(y)
    return np.quantile(delta, [0.025, 0.50, 0.975])


def run():
    sim = Replay("recent")
    specs = models()
    bench, orig = sim.benchmark()
    o = pd.read_parquet(TAPES / "recent/features.parquet", columns=["intra", "j"])
    inside = np.zeros_like(sim.eligible)
    inside[o.intra, o.j] = True
    old = {(x.signal, x.code) for x in orig.itertuples() if x.entry}
    rows = []
    sensitivity = []
    for name in (
        "pre",
        "joint",
        "sent",
        "mix",
        "wide",
        "fit2024",
        "fit2026",
        "tuned2026",
    ):
        base = specs[name]
        for variant, model in perturbations(base):
            d, orders = sim.run(model)
            out = stats(d)
            sensitivity.append(dict(model=name, variation=variant, **out))
            if variant != "base":
                continue
            trades = orders[orders.net.notna()]
            t = np.searchsorted(sim.graph_days, trades.signal)
            j = np.searchsorted(sim.graph_codes, trades.code)
            overlap = len(old & set(zip(trades.signal, trades.code)))
            bands = paired_bootstrap(d, bench)
            ys = pd.DataFrame(periods(d))
            best = ys[ys.period.str.startswith("20")].net.max()
            rows.append(
                dict(
                    model=name,
                    n=len(trades),
                    old_missing=int((~inside[t, j]).sum()),
                    overlap=overlap,
                    best_trade=trades.net.max(),
                    net_ex_best=(1 + out["net"]) / (1 + trades.net.max()) - 1,
                    net_ex_year=(1 + out["net"]) / (1 + best) - 1,
                    combined_delta_low=bands[0],
                    median=bands[1],
                    high=bands[2],
                )
            )
    checks = pd.DataFrame(rows)
    checks.to_csv(OUT / "diagnostics.csv", index=False)
    test = pd.DataFrame(sensitivity)
    test.to_csv(OUT / "perturbations.csv", index=False)
    print(
        checks[checks.model.isin(["fit2026", "sent"])].round(4).to_string(index=False)
    )
    print(
        test[
            (test.model == "fit2026")
            & test.variation.isin(
                ["base", "disable_group", "yes_cap_150", "no_cap_150"]
            )
        ]
        .round(4)
        .to_string(index=False)
    )
    # 选股编码 -1 表示弃权，不允许将负索引解释为股票或规则。
    votes = []
    for early in (True, False):
        route = consensus(sim, early)
        start = "20220101" if early else "20250101"
        d, q = sim.run(None, start=start, route=route)
        key = "vote_2021" if early else "vote_2024"
        q.to_csv(OUT / (key + "_orders.csv"), index=False, encoding="utf-8-sig")
        d.to_csv(OUT / (key + "_daily.csv"), index=False)
        votes.extend(dict(model=key, **r) for r in periods(d))
        print(key, stats(d))
    pd.DataFrame(votes).to_csv(OUT / "voting.csv", index=False)


if __name__ == "__main__":
    run()
