"""报价与预算分层复用。相同委托的个股成交顺序与预算无关，但所有交易日的账户净值必须重算。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numba import njit, prange

from research.auction_v4_20261219.config import MODES
from research.auction_v4_20261219.guarded import EMPTY, march
from research.auction_v4_20261219.reoffer import policy
from research.board_v4_20261220.accounts import daily

from .designs import (
    BR,
    BREAK,
    D2,
    LA,
    LEAD,
    NP,
    NW,
    PRICES,
    RESERVE,
    SALES,
    SIZES,
    TRAIL,
    WEIGHTS,
    codes,
    decode,
    encode,
)

NO_DEPTH = np.zeros((0, 0, 2), np.int32)


@njit(cache=True)
def quote_path(
    days, bars, original, cool, calm, start, end, price, rule, mode, depth=NO_DEPTH
):
    plan = original.copy()
    for t in range(start, end):
        if plan[t, 0] > 0:
            plan[t, 1] -= price[0]
            plan[t, 2] = price[2]
        elif plan[t, 0] < 0:
            plan[t, 1] -= price[1]
            plan[t, 2] = price[3]
            plan[t, 3] = price[4]
    tx = march(days, bars, plan, cool, calm, start, end, rule, mode, EMPTY)
    if len(depth):
        # 只有已按原报价成交的订单才查分钟。每次只加入最早的一次失败，随后重排全部未来。
        failed = np.zeros((end, 3))
        for j in range(len(tx)):
            if not (tx[j, 3] or tx[j, 10]):
                continue
            buy = tx[j, 10] > 0
            side = 0 if buy else 2
            threshold = tx[j, 15 if buy else 19]
            src = int(tx[j, 14])
            t = start + j
            sid = abs(int(tx[j, 13]))
            q = bars.values[t, bars.index[sid, 1]]
            if q[12] and (q[1] < threshold if buy else q[1] > threshold):
                continue
            if not 0 < t - src < depth.shape[1]:
                raise ValueError("订单超出分钟表")
            bound = depth[src, t - src, 0 if buy else 1]
            if bound < 0:
                raise ValueError("分钟未覆盖已成交委托")
            if not bound:
                continue
            if threshold <= bound if buy else threshold >= bound:
                failed[t, side] = 1.0
                tx = march(days, bars, plan, cool, calm, start, end, rule, mode, failed)
                if tx[j, 10 if buy else 3]:
                    raise ValueError("订单仍成交")
    return tx


@njit(cache=True, parallel=True)
def sweep(
    days,
    bars,
    original,
    cool,
    calm,
    prices,
    offers,
    weights,
    start,
    end,
    mode,
    depth=NO_DEPTH,
):
    rows = end - start
    n = weights.shape[1]
    metrics = np.empty((len(prices), n, 4), np.float64)
    counts = np.empty((len(prices), 3), np.int32)
    for i in prange(len(prices)):
        result = quote_path(
            days,
            bars,
            original,
            cool,
            calm,
            start,
            end,
            prices[i],
            offers[i],
            mode,
            depth,
        )
        equity = np.ones(n)
        high = np.ones(n)
        low = np.ones(n)
        largest = np.ones(n)
        second = np.ones(n)
        last = np.ones(n)
        origin = 0.0
        entry = -1
        wins = 0
        deals = 0
        for day in range(rows):
            if result[day, 10] > 0:
                entry = int(result[day, 14])
                origin = result[day - 1, 0]
            if result[day, 6] <= 0 and result[day, 3] <= 0:
                continue
            # 原账户按 25% 或 50% 档成交。股数相对新信号的预算严格成比例。
            ret = result[day, 0] / origin - 1.0
            for j in range(n):
                now = equity[j] * (1 + ret * weights[entry, j])
                last[j] = now
                high[j] = max(high[j], now)
                low[j] = min(low[j], now / high[j])
            if result[day, 3] > 0:
                wins += int(result[day, 4])
                deals += 1
                for j in range(n):
                    growth = 1 + ret * weights[entry, j]
                    second[j] = max(second[j], min(largest[j], growth))
                    largest[j] = max(largest[j], growth)
                    equity[j] = last[j]
        counts[i, 0] = wins
        counts[i, 1] = deals
        counts[i, 2] = int(result[-1, 6] > 0)
        adjust = 0.65 * ((wins + 5.0) / (deals + 10.0) - 0.5)
        for j in range(n):
            dd = 1 - low[j]
            score = 242.0 / rows * np.log(last[j]) + adjust - 0.8 * dd
            metrics[i, j, 0] = last[j] - 1.0
            metrics[i, j, 1] = dd
            metrics[i, j, 2] = score
            metrics[i, j, 3] = score - 242.0 / rows * np.log(largest[j] * second[j])
    return metrics, counts


def measured(item, start, stop, mode):
    f = daily(item, start, mode, stop or None)
    n = int(f.sold.sum())
    w = int(f.win.sum())
    dd = f.drawdown.max()
    nav = f.nav.iat[-1]
    score = (
        np.log(nav) * 242 / len(f) + 0.65 * ((w + 5.0) / (n + 10.0) - 0.5) - 0.8 * dd
    )
    before = f.nav.shift(fill_value=1.0).loc[f.bought > 0].to_numpy()
    trades = f.nav.loc[f.sold > 0].to_numpy() / before[:n]
    top = np.sort(np.maximum(1.0, trades))[-2:]
    return np.array(
        [nav - 1, dd, score, score - 242.0 / len(f) * np.log(top).sum()]
    ), np.array([w, n, int(f.held.iat[-1])])


@dataclass
class Result:
    start: int
    stop: int
    mode: str
    metrics: np.ndarray
    counts: np.ndarray

    @property
    def win(self):
        return self.counts[:, 0] / np.maximum(1, self.counts[:, 1])

    def row(self, idx):
        i, j = divmod(int(idx), self.metrics.shape[1])
        w, n, held = self.counts[i]
        gain, dd, score, safe = self.metrics[i, j]
        return dict(
            w=w,
            n=n,
            held=held,
            win=w / max(1, n),
            gain=gain,
            dd=dd,
            score=score,
            guarded=safe,
        )

    def relative(self, field=3):
        val = self.metrics[:, :, field]
        return val - val.ravel()[encode(D2)]


class Grid:
    def __init__(self, lab):
        self.lab = lab
        self.prices = np.array(PRICES, np.int32)
        self.offers = np.asarray([policy(*r[-2:]) for r in PRICES], float)
        self.weights = np.ascontiguousarray(
            np.column_stack([lab.budget(w) for w in WEIGHTS])
        )
        assert self.weights.min() > 0 and self.weights.max() <= 1.25
        self.verification = []

    def evaluate(self, start, stop=0, mode="matched", limit=None):
        a = self.lab.a
        lo, hi = a.days.searchsorted([start, stop or 20990101])
        v, c = sweep(
            a.days,
            a.x.bars,
            a.p,
            a.cool,
            a.calm,
            self.prices[:limit],
            self.offers[:limit],
            self.weights,
            lo,
            hi,
            MODES.index(mode),
        )
        assert (
            np.isfinite(v).all()
            and v[:, :, 0].min() > -1
            and v[:, :, 1].min() >= 0
            and (c[:, 0] <= c[:, 1]).all()
        )
        return Result(start, stop, mode, v, c)

    def test(self, result, additional=()):
        seed = np.random.default_rng(2026122001 + result.start + result.stop)
        m = result.metrics
        choices = {
            0,
            m.shape[0] * NW - 1,
            *seed.integers(m.shape[0] * NW, size=64),
            *additional,
        }
        for field in range(4):
            choices.add(m[:, :, field].argmax())
            choices.add(m[:, :, field].argmin())
        if len(m) == NP:
            choices.update(codes().values())
        worst = 0.0
        for pos in sorted(choices):
            x, y = measured(
                self.lab.make(decode(pos)), result.start, result.stop, result.mode
            )
            i, j = divmod(int(pos), NW)
            worst = max(worst, np.max(np.abs(x - m[i, j])))
            np.testing.assert_allclose(x, m[i, j], atol=1e-10, rtol=1e-11)
            np.testing.assert_array_equal(y, result.counts[i])
        self.verification.append(
            dict(
                start=result.start,
                stop=result.stop,
                mode=result.mode,
                checks=len(choices),
                error=worst,
            )
        )


def links(dims, price):
    """沿一条数轴走一格。固定倍率用所有最低斜率配置的均值作为一格。"""
    length = int(np.prod(dims))
    arr = np.arange(length).reshape(dims)
    assert arr.ndim in (2, 6)
    edges = [[] for _ in range(length)]
    for ax, n in enumerate(dims):
        if ax == len(dims) - 1 and price:
            continue
        if ax == 0 and not price:
            continue
        x = np.moveaxis(arr, ax, 0)
        for src, dst in zip(x[:-1].reshape(-1), x[1:].reshape(-1), strict=True):
            edges[src].append(dst)
            edges[dst].append(src)
    if price:
        for row in arr.reshape(-1, len(SALES)):
            for j, (bp, t) in enumerate(SALES):
                p = row[j]
                if j == 0:
                    edges[p].append(row[1])
                    continue
                if j == 1:
                    edges[p].append(row[0])
                if j + 3 < len(row):
                    edges[p].append(row[j + 3])
                if j >= 4:
                    edges[p].append(row[j - 3])
                if t > 1:
                    edges[p].append(row[j - 1])
                if t < 3:
                    edges[p].append(row[j + 1])
    else:
        table = arr[:-1].reshape(6, 6, 4, len(RESERVE))
        for ax in range(3):
            x = np.moveaxis(table, ax, 0)
            for src, dst in zip(x[:-1].reshape(-1), x[1:].reshape(-1), strict=True):
                edges[src].append(dst)
                edges[dst].append(src)
        for c in range(len(RESERVE)):
            for s in table[:, :, 0, c].ravel():
                edges[s].append(arr[-1, c])
                edges[arr[-1, c]].append(s)
    n = max(map(len, edges))
    ix = np.zeros((length, n), np.int32)
    weight = np.zeros((length, n))
    for j, nb in enumerate(edges):
        assert j not in nb and len(set(nb)) == len(nb)
        ix[j, : len(nb)] = nb
        weight[j, : len(nb)] = 1.0
        if not price and j >= length - len(RESERVE):
            weight[j, 1 : len(nb)] = 1 / 36.0
    return ix, weight


@njit(cache=True, parallel=True)
def nearby(raw, pi, pw, wi, ww):
    out = np.empty_like(raw)
    for i in prange(raw.shape[0]):
        for j in range(raw.shape[1]):
            total = raw[i, j]
            n = 1.0
            for k in range(pi.shape[1]):
                if pw[i, k] == 0:
                    break
                total += pw[i, k] * raw[pi[i, k], j]
                n += pw[i, k]
            for k in range(wi.shape[1]):
                if ww[j, k] == 0:
                    break
                total += ww[j, k] * raw[i, wi[j, k]]
                n += ww[j, k]
            out[i, j] = total / n
    return out


class Local:
    def __init__(self):
        dims = tuple(map(len, [LA, BR, LEAD, BREAK, TRAIL, SALES]))
        self.edges = (*links(dims, True), *links((len(SIZES), len(RESERVE)), False))
        self.distance_p = np.array(
            [sum(x != y for x, y in zip(row, D2[:7], strict=True)) for row in PRICES]
        )
        self.distance_w = np.array(
            [sum(x != y for x, y in zip(row, D2[7:], strict=True)) for row in WEIGHTS]
        )

    def blur(self, diff):
        return nearby(nearby(diff, *self.edges), *self.edges)

    def best(self, table):
        # 限制并列判定在远小于账户验证容差的量级。
        ix = np.flatnonzero(table >= table.max() - 1e-12)
        distance = self.distance_p[ix // NW] + self.distance_w[ix % NW]
        return int(ix[distance.argmin()])

    def neighbors(self, k):
        i, j = divmod(k, NW)
        pi, pw, wi, ww = self.edges
        return [
            k,
            *[int(t * NW + j) for t in pi[i, pw[i] > 0]],
            *[int(i * NW + t) for t in wi[j, ww[j] > 0]],
        ]
