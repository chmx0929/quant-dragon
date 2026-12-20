"""固定方案做测量误差和日历中断。所有策略共享扰动，且故障直到委托当日才生效。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import batch, catalog, challenge, inputs, ledger
from . import engine as e
from . import rules as r

N = 2048
SEED = 2026122010
PANEL = ("H0", "H10", "H75", "H20", "T30", "U", "U80", "U80_hold", "H80")
COMPARE = ("v4", "K15W", "KK4", "Q", "J", "H0", "H10", "U80_hold")
FIELDS = ("gain", "dd", "win", "sharpe", "switch_buys", "log")
SCORES = {
    "quality": (1, 0, 0),
    "market": (0, 1, 0),
    "funds": (0, 0, 1),
    "all": (1, 1, 1),
}


# 信号本身和原始收盘不改。仅对 q3/q7、m5、m1 加误差，保留评分原上下界。
@njit(cache=True, parallel=True)
def perturb(t, signals, index, models, money, lo, ev, shifts, scale):
    end = len(t.day)
    days = np.zeros((0, 0))
    blank = np.zeros((0, 0, 0))
    path = np.empty(0)
    out = np.empty((len(models), len(shifts), e.NSTAT))
    for j in prange(len(shifts)):
        q = signals[2].copy()
        m = signals[3].copy()
        for i in range(lo, end):
            if t.code[i] >= 0:
                a = shifts[j, i - lo, 0] * scale[0]
                for col in (3, 7):
                    q[i, col] = max(-1.0, min(1.0, q[i, col] + a))
            for x, col in ((1, 5), (2, 1)):
                m[i, col] = max(
                    -1.0, min(1.0, m[i, col] + shifts[j, i - lo, x] * scale[x])
                )
        f = inputs.Feed(t, signals[0], signals[1], q, m, signals[4])
        for k in range(len(models)):
            e.trade(
                f,
                models[k : k + 1],
                money[k : k + 1],
                index,
                lo,
                end,
                0,
                0,
                ev,
                out[k, j],
                days,
                blank,
                blank,
                path,
            )
    return out


def note(x, y, metadata, key, ref=""):
    paired = y is not None
    for name in FIELDS:
        col = "gain" if name == "log" else name
        u = x[:, e.FIELDS.index(col)]
        if name == "log":
            u = np.log1p(u)
        if paired:
            v = y[:, e.FIELDS.index(col)]
            u = u - (np.log1p(v) if name == "log" else v)
        assert np.isfinite(u).all()
        q = np.quantile(u, [0, 0.05, 0.10, 0.5, 0.90, 0.95, 1.0])
        yield dict(
            **metadata,
            tag=key,
            reference=ref,
            metric=name,
            n=len(u),
            mean=np.mean(u),
            low=q[0],
            p05=q[1],
            p10=q[2],
            median=q[3],
            p90=q[4],
            p95=q[5],
            high=q[6],
            up=(u > 1e-9).mean(),
            flat=(abs(u) <= 1e-9).mean(),
            down=(u < -1e-9).mean(),
        )


def summary(keys, result, params):
    d = dict(zip(keys, result, strict=True))
    for k, x in d.items():
        yield from note(x, None, params, k)
        if k not in PANEL:
            continue
        for ref in COMPARE:
            if ref in d and ref != k:
                yield from note(x, d[ref], params, k, ref)


def errors(data, all_keys):
    selected = {k: all_keys[k] for k in PANEL}
    for p in selected.values():
        assert p.left.quality in (3, 7) and p.left.market == 5 and p.funds.method == 8
    keys = list(selected)
    models = np.array([[p.left, p.right] for p in selected.values()], np.int32)
    w = np.array([p.funds for p in selected.values()], np.int32)
    args = (
        data.t,
        data.feed[1:],
        np.zeros(len(data.days), np.int32),
        models,
        w,
        data.lo(),
        e.faults(data.t),
    )
    width = len(data.days) - data.lo()
    rng = np.random.default_rng(SEED)
    # 各维误差共用相同日历和种子。误差大小只作为测试档位。
    values = rng.uniform(-1, 1, (N, width, 3))
    base = batch.frame(data, selected)
    trial = perturb(*args, values[:2], np.zeros(3))
    np.testing.assert_allclose(base.to_numpy(), trial[:, 0], atol=1e-9)
    out = []
    level = []
    sig = sha256(values.astype("<f8").tobytes()).hexdigest()
    for title, mask in SCORES.items():
        for points in (1, 5, 10):
            scale = np.array(mask) * points * 0.01
            z = perturb(*args, values, scale)
            # 完全独立的第一条扰动按普通全日志引擎逐一校对。
            f = data.feed
            q = f.q.copy()
            m = f.m.copy()
            j = data.lo()
            for col in (3, 7):
                q[j:, col] = np.where(
                    data.t.code[j:] >= 0,
                    np.clip(q[j:, col] + values[0, :, 0] * scale[0], -1, 1),
                    0,
                )
            m[j:, 5] = np.clip(m[j:, 5] + values[0, :, 1] * scale[1], -1, 1)
            m[j:, 1] = np.clip(m[j:, 1] + values[0, :, 2] * scale[2], -1, 1)
            test = replace(data, feed=f._replace(q=q, m=m))
            for i, p in enumerate(selected.values()):
                np.testing.assert_allclose(
                    e.run(test, p)[0].to_numpy(), z[i, 0], atol=1e-10
                )
            out.extend(
                summary(keys, z, dict(source=title, points=points, seed=SEED, sha=sig))
            )
            fixed = np.ones((2, width, 3))
            fixed[0] *= -1
            b = perturb(*args, fixed, scale)
            for k, a in zip(keys, b, strict=True):
                for sign, row in zip((-1, 1), a, strict=True):
                    level.append(
                        dict(
                            source=title,
                            points=sign * points,
                            tag=k,
                            **dict(zip(e.FIELDS, row, strict=True)),
                        )
                    )
            print("误差", title, points, flush=True)
    return pd.DataFrame(out), pd.DataFrame(level)


def interruption(mask, start, kind):
    # 只记录实际发生中断的交易日。包含未申报日，日期不根据事后是否出现机会而抽取。
    a, b = np.nonzero(mask)
    count = mask.sum(axis=1)
    pos = np.arange(len(a)) - (np.cumsum(count) - count)[a]
    cols = {"buy": (0,), "sell": (1,), "both": (0, 1), "quotes": (6,)}[kind]
    x = np.full((len(mask), count.max() * len(cols), 3), -1, dtype=np.int32)
    for j, key in enumerate(cols):
        loc = pos * len(cols) + j
        x[a, loc, 0] = b + start
        x[a, loc, 1] = key
        x[a, loc, 2] = 1 if key == 6 else -1
    return x


def exposures(data, plans):
    days = len(data.days) - data.lo()
    out = []
    for width in (1, 5):
        rng = np.random.default_rng(SEED + width)
        sample = np.repeat(rng.random((N, (days + width - 1) // width)), width, axis=1)[
            :, :days
        ]
        for rate in (5, 10, 20):
            mask = sample < rate * 0.01
            cases = [("both", "matched")]
            if width == 1:
                cases += [
                    ("buy", "matched"),
                    ("sell", "matched"),
                    ("quotes", "matched"),
                    ("both", "joint_late"),
                ]
            for order, mode in cases:
                actions = interruption(mask, data.lo(), order)
                # 对照第一路径用全量事件矩阵，不能把遗漏委托提前写进首名或持有逻辑。
                ev = e.faults(data.t)
                first = actions[0, actions[0, :, 0] >= 0]
                ev[first[:, 0], first[:, 1]] = first[:, 2]
                stats = []
                for p in plans.values():
                    row = batch.shocks(data, p, actions, mode=mode).to_numpy()
                    np.testing.assert_allclose(
                        e.run(data, p, shock=ev, mode=mode)[0].to_numpy(),
                        row[0],
                        atol=1e-10,
                    )
                    stats.append(row)
                out.extend(
                    summary(
                        plans,
                        stats,
                        dict(
                            kind=order,
                            mode=mode,
                            span=width,
                            rate=rate,
                            average=mask.mean(),
                            seed=SEED + width,
                            sha=sha256(mask.tobytes()).hexdigest(),
                        ),
                    )
                )
                print("日历", order, mode, width, rate, flush=True)
    return pd.DataFrame(out)


def synthetic(data, plans):
    """仅在内存中替换旧股的三日行情。两日停牌或一字跌停，第三日恢复可成交。"""
    day = 20250819
    pos = data.lo(day)
    t = data.t
    s = data.lo(20250813)
    c = t.code[s]
    assert data.names[c] == "600106.SH" and data.names[t.code[pos - 1]] == "000063.SZ"
    records = []
    for regime in ("halt", "floor"):
        test = data.trim(data.days[pos + 3])
        bars = test.t.bars.copy()
        depth = test.t.depth.copy()
        val = int(bars[pos - 1, c, 4])
        for j in range(pos, pos + 3):
            row = bars[j, c]
            upper = (val * 11 + 5) // 10
            floor = (val * 9 + 5) // 10
            row[0], row[5], row[6] = val, upper, floor
            if j == pos + 2:
                row[1:5] = [val + 12, val + 30, val - 4, val + 8]
                row[9:13] = 1
                depth[j, c] = [val - 4, val + 30] * 4
                val += 8
            elif regime == "floor":
                val = floor
                row[1:5] = val
                row[9:13] = [1, 0, 1, 1]
                depth[j, c] = val
            else:
                row[1:5] = 0
                row[9:13] = 0
                depth[j, c] = -1
            row[8] = val * 0.01 * row[7]
            row[13] = row[1] * 0.01 * row[7]
        test = replace(
            test, feed=test.feed._replace(t=test.t._replace(bars=bars, depth=depth))
        )
        for k in ("H10", "T30", "U80", "H75"):
            v = plans[k]
            for partial in (False, True):
                z = e.faults(test.t)
                if partial:
                    z[pos, 4] = 50
                    z[pos + 2, 5] = 50
                st, g, ba, lot = e.run(test, v, shock=z)
                ledger.validate(
                    test, st, ledger.record(g), ba, lot, ledger.trades(test, g, lot)
                )
                for h in range(3):
                    old = lot[h - 3, 0]
                    new = lot[h - 3, 1]
                    assert int(old[0]) == s + 1 and int(new[0]) == pos
                    assert max(old[20:22]) >= pos + 1
                    if h == 0:
                        assert (
                            new[1] > 0
                            and new[1] <= ba[-4, 0, 2] + 1e-10
                            and new[2] == 0
                        )
                    if h < 2:
                        assert old[2] == 0 and old[10] + old[11] > 0.9999999
                        assert g.fails.iloc[h - 3] > 0
                    else:
                        assert old[2] > 0 and ((old[10] + old[11]) > 0) == partial
                    portion = old[10] + old[11]
                    records.append(
                        dict(
                            kind=regime,
                            partial=partial,
                            tag=k,
                            day=g.index[h - 3],
                            pre_cash=ba[h - 4, 0, 0],
                            pre_frozen=ba[h - 4, 0, 2],
                            new_buy=new[1],
                            new_sale=new[2],
                            old_sale=old[2],
                            old_left=portion,
                            old_floor=int(bars[pos + h, c, 6]),
                            attempts=int(g.orders.iloc[h - 3]),
                            fails=int(g.fails.iloc[h - 3]),
                            cash=ba[h - 3, 0, 0],
                        )
                    )
    return pd.DataFrame(records)


def run(data):
    start = monotonic()
    inputs.check()
    models = {
        **r.OLD,
        **catalog.from_archive(("H0", "H10", "H20", "H75")),
        **challenge.focus(),
    }
    plans = {k: models[k] for k in (*r.OLD, *PANEL)}
    scenarios = synthetic(data, plans)
    print("合成样例", len(scenarios), round(monotonic() - start, 1), flush=True)
    noise, shift = errors(data, plans)
    reject = exposures(data, plans)
    return dict(noise=noise, shift=shift, reject=reject, synthetic=scenarios)
