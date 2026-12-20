"""跨股票的独立机会。训练只接收非第一名，按信号日聚类，与真实单仓路径分开。"""

from __future__ import annotations
from dataclasses import dataclass
import numpy as np
from numba import njit
from research.regime_v4_20261219.panel import restore, cfg, model
from .config import HERE, filehash, read, base, write
from .account import pay, sell, price

TRANSFER_SEAL = "5b478c6cc1d0b1bb1a0163ebc96bbd148925b4b45bf695aeccfd8057851a8a7a"
HORIZON = 12
BIDS = (0, -25, -50, -75, -100, -150, -200, 50)
OFFERS = (-200, -100, -50, 0, 50, 100, 150, 200)
HOLDS = (-2, -1, 1, 2)
TARGETS = [
    "v4",
    *[f"buy_{bp}" for bp in BIDS[1:]],
    *[f"sell_{bp}" for bp in OFFERS],
    *[f"hold_{n}" for n in HOLDS],
]
MODIFY = np.array(
    [(bp, -10000, 0) for bp in BIDS]
    + [(0, bp, 0) for bp in OFFERS]
    + [(0, -10000, n) for n in HOLDS],
    np.int64,
)
# 仅使用在信号日收盘已经存在的截面特征。历史盘前证明不作为训练特征或目标的输入。
FIELDS = [0, 1, 2, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 25, 28, 29, 30, 32, 33]
NAMES = "day_return r3 r5 r20 body location amount price volume ma5 ma20 breakout prev rho peer1 peer3 peer5 peer20 wide".split()
DAILY = "above20 advance market_vol score up_share lock_ratio strong_share drop_share".split()
OTHER = "leader gate heat5 volume5 index5 index20 breadth5 follow5 age60heat concentration".split()
VOL = "std10 gap10 tail10 range10 today_range".split()
VARIABLES = NAMES + DAILY + OTHER + VOL


@dataclass
class Population:
    x: object
    t: np.ndarray
    j: np.ndarray
    lead: np.ndarray
    gate: np.ndarray
    first: np.ndarray
    features: np.ndarray
    y: np.ndarray
    buy: np.ndarray
    finished: np.ndarray
    draw: np.ndarray

    @property
    def sample(self):
        return (~self.first) & (self.t + HORIZON < len(self.x.days))

    @property
    def universe(self):
        return self.first & self.gate


def collect(p, x):
    """按原分支技术形态、风险过滤、领涨 5% 门组织对照。真实交易候选仍只有原第一名。"""
    m = x.frame
    route = (m.above20 >= 0.5).to_numpy()
    flag = np.where(
        route,
        (m.score >= 70) & (m["count"] >= 80),
        (m.advance > 0.5) & (m.market_vol > 1.1),
    )
    idx, symbols, first = [], [], []
    for t in range(len(p.days)):
        if p.days[t] < 20110101:
            continue
        leg = cfg.LEADER if route[t] else cfg.BREAKOUT
        best, _, _, d = model._rank_parts(p.f[t], p.eligible[t], leg)
        valid = d["technical"]
        if route[t]:
            valid = valid & (p.f[t, :, 12] >= 5)
        j = np.flatnonzero(valid)
        idx.extend([t] * len(j))
        symbols.extend(j)
        first.extend(j == best)
    t = np.array(idx, dtype=np.int32)
    j = np.array(symbols, dtype=np.int32)
    first = np.asarray(first, dtype=bool)
    leader = route[t]
    opened = flag[t]
    live = first & opened
    # 当日选股资格和证券必须逐一对应原策略。未通过首名复核时不能将第二名转成第一名。
    plan = base(x)
    at = np.flatnonzero((plan[:, 0] != 0) & (x.days >= 20110101))
    np.testing.assert_array_equal(t[live], at)
    np.testing.assert_array_equal(
        p.codes[j[live]], x.stocks[abs(plan[at, 0]).astype(int)]
    )
    assert np.all(p.eligible[t, j])
    return t, j, leader, opened, first


def features(p, x, t, j, leader, opened):
    m = x.frame
    out = p.f[t, j][:, FIELDS].astype(float)
    out[:, [6, 7, 8]] = np.log1p(np.maximum(0, out[:, [6, 7, 8]]))

    def ratio(v):
        return v.rolling(5).mean() / v.rolling(60).mean().shift(1) - 1

    c = m["count"]
    other = np.column_stack(
        [
            ratio(c),
            ratio(m.amount),
            m.sse.pct_change(5),
            m.sse.pct_change(20),
            m.advance.rolling(5).mean(),
            m.follow.rolling(5).mean(),
            ratio(m.m_hits / m.m_count),
            m.concentration,
        ]
    )
    rows = np.column_stack([out, m[DAILY].to_numpy()[t], leader, opened, other[t]])
    # 过去十日波动与下探幅度。缺记录的窗口保留缺失，训练时按开发样本填充。
    at = t[:, None] - np.arange(10)
    col = j[:, None]
    a = p.arrays
    ref, op, hi, lo = (
        a[name][np.maximum(0, at), col].astype(float)
        for name in ("ref", "open", "high", "low")
    )
    good = (at >= 0) & (ref > 0) & (op > 0) & (hi >= lo) & (lo > 0)
    ref[~good] = np.nan
    ret = np.where(good, p.f[np.maximum(0, at), col, 0], np.nan).astype(float)
    width = 100 * (hi - lo) / ref
    vol = np.column_stack(
        (
            np.std(ret, axis=1),
            np.std(100 * op / ref, axis=1),
            np.mean(100 * (1 - lo / ref), axis=1),
            np.mean(width, axis=1),
            width[:, 0],
        )
    )
    matrix = np.column_stack((rows, vol))
    assert len(VARIABLES) == matrix.shape[1]
    matrix[~np.isfinite(matrix)] = np.nan
    return matrix


@njit(cache=True)
def outcomes(q, a, values):
    """返回每元预留的盈亏、建仓指示、是否已卖和到卖出前的最差收盘表现。
    未成交不投入。第十二日末还未卖出的按当日盯市，无交易当日不提前释放资金。
    """
    r = np.zeros((len(q), len(values), 4))
    unavailable = 0
    for i in range(len(q)):
        e = q[i, 0]
        if not (e[9] and 0 < e[6] < e[0] < e[5] < 9999900 and e[7] > 0):
            continue
        for u in range(len(values)):
            delta, ask, dh = values[u]
            cap = min(0, (-50 if a[i] else 0) + delta)
            lim, b = pay(e[0], e[1], e[2], e[3], e[5], e[6], cap, True, 0, 0)
            if b <= 0:
                continue
            r[i, u, 1] = 1.0
            cost = top = b * 0.01 * e[7]
            spent = b / lim
            hold = (6 if a[i] else 4) + dh
            due = False
            failed = 0
            mark = cost
            for d in range(len(q[i])):
                z = q[i, d]
                if due:
                    if d < 1:
                        raise ValueError("独立机会违反 T+1")
                    if 0 < z[6] < z[0] < z[5] < 9999900:
                        min_price = price(
                            1 if ask > -10000 else 0,
                            ask,
                            1,
                            0,
                            failed,
                            cost,
                            mark,
                            z[0],
                            z[6],
                            z[5],
                        )
                        sale = sell(z, min_price, True, 0, 0, False)
                        if sale > 0:
                            mark = sale * 0.01 * z[7]
                            r[i, u, 2] = 1.0
                            break
                    failed += 1
                if not np.isfinite(z[8]) or z[8] <= 0:
                    # 缺失不能被当成成功卖出，整个机会的标签无效，另计数量。
                    unavailable += 1
                    mark = np.nan
                    break
                mark = z[8]
                top = max(top, mark)
                r[i, u, 3] = min(r[i, u, 3], spent * (mark / cost - 1.0))
                if d + 1 >= hold or (not a[i] and mark <= top * (0.97 + 1.0e-11)):
                    due = True
            r[i, u, 0] = spent * (mark / cost - 1.0)
            r[i, u, 3] = min(r[i, u, 3], r[i, u, 0])
    return r, unavailable


def build(early=False):
    assert filehash(HERE / "TRANSFER_PLAN.md") == TRANSFER_SEAL
    x = read(early)
    p = restore(early)
    np.testing.assert_array_equal(x.days, p.days)
    t, j, lead, gate, first = collect(p, x)
    z = features(p, x, t, j, lead, gate)
    length = int(np.searchsorted(t, len(x.days) - HORIZON))
    y = np.full((len(t), len(MODIFY), 4), np.nan)
    lost = 0
    for i in range(0, length, 4096):
        sl = slice(i, min(i + 4096, length))
        ticks = p.bars(t[sl, None] + np.arange(1, HORIZON + 1), j[sl, None])
        y[sl], count = outcomes(ticks, lead[sl], MODIFY)
        lost += count
    assert len(np.unique(t[first & gate])) == int((first & gate).sum())
    print(
        "独立机会",
        early,
        len(t),
        int((gate & ~first).sum()),
        "首名",
        int(first.sum()),
        "真实计划池",
        int((first & gate).sum()),
        "标签缺失格",
        lost,
        flush=True,
    )
    return Population(
        x,
        t,
        j,
        lead,
        gate,
        first,
        z,
        y[:, :, 0].copy(),
        y[:, :, 1].copy(),
        y[:, :, 2].copy(),
        y[:, :, 3].copy(),
    )


def means(t, v):
    """同日等权，只把交易日作为第一层统计单位。"""
    cnt = np.bincount(t)
    return np.bincount(t, weights=v)[cnt > 0] / cnt[cnt > 0]


def diagnostics(pop):
    rows = []
    t, gate = pop.t, pop.gate
    year = pop.x.days[t] // 10000
    for period in (
        [(2011, 2016)]
        if year.max() < 2020
        else [(2017, 2023), (2024, 2026), (2017, 2026)]
    ):
        common = (
            (year >= period[0]) & (year <= period[1]) & (t + HORIZON < len(pop.x.days))
        )
        for mask, domain in (
            (pop.first & gate, "top"),
            (~pop.first & gate, "gate"),
            (~pop.first, "all"),
        ):
            for kind, route in (
                ("both", np.ones(len(t), bool)),
                ("A", pop.lead),
                ("B", ~pop.lead),
            ):
                valid = common & mask & route
                for k, target in enumerate(TARGETS):
                    ok = valid & np.isfinite(pop.y[:, 0] + pop.y[:, k])
                    if not ok.any():
                        continue
                    s = t[ok]
                    g = pop.y[ok, k]
                    m = means(s, g)
                    diff = means(s, g - pop.y[ok, 0])
                    rows.append(
                        dict(
                            period=f"{period[0]}-{period[1]}",
                            group=domain,
                            branch=kind,
                            policy=target,
                            count=ok.sum(),
                            missing=valid.sum() - ok.sum(),
                            days=len(m),
                            invest=means(s, pop.buy[ok, k]).mean(),
                            incomplete=int(
                                np.sum(pop.buy[ok, k] - pop.finished[ok, k])
                            ),
                            average=m.mean(),
                            diff=diff.mean(),
                            median_gap=np.median(diff),
                            positive=(diff > 1e-10).sum(),
                            loss=(diff < -1e-10).sum(),
                            changed=int(
                                np.sum(np.abs(pop.y[ok, k] - pop.y[ok, 0]) > 1e-10)
                            ),
                            downside=means(s, pop.draw[ok, k]).mean(),
                            sd=diff.std(),
                        )
                    )
    return rows


if __name__ == "__main__":
    write("opportunities", diagnostics(build(False)) + diagnostics(build(True)))
