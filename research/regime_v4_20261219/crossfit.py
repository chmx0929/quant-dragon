"""第 2 至 10 名的历史机会用作训练。首名与第 11 至 20 名的模拟结果不会进入拟合。

训练日聚合后才计算每种动作的增量。收盘日的市场特征与未来用于训练的收益标签严格分开。
"""

from __future__ import annotations
import numpy as np
import pandas as pd

from .panel import HERE, digest
from .engine import SID, CAP, HOLD, NORMAL, LOW, simulate
from .policies import core
from .transfer import universe
from .opportunities import isolated
from .proof import account
from .validation import ASSUME, edge, persist, window
from .mechanism import SLICES
from .revisit import full_book

ACT = ("V4", "bid", "risk", "short", "long")
MATRIX = ("V4", "guarded", "maximum", "bid", "risk", "short", "long")


def adjust(plan, actions):
    p = plan.copy()
    kind = np.asarray(actions)
    shorter = kind == 3
    longer = kind == 4
    p[kind == 1, CAP] -= 50
    p[kind == 2, NORMAL] *= 0.5
    p[kind == 2, LOW] *= 0.5
    p[shorter, HOLD] = np.where(p[shorter, SID] > 0, 4, 3)
    p[longer, HOLD] = np.where(p[longer, SID] > 0, 8, 6)
    return p


def snapshots(m):
    """市场输入只用信号当日及以前。成交额与此前 60 日相比以适应市场规模。"""

    def relative(v, short=20):
        prior = v.shift().rolling(60).mean().replace(0, np.nan)
        return v.rolling(short).mean() / prior

    columns = [
        m.above20.ge(0.5).astype(float),
        m.above20,
        m.advance.rolling(5).mean(),
        m.sse / m.sse.shift(20) - 1,
        m.sse.rolling(120).rank(pct=True),
        m.sse_1.rolling(20).std(),
        relative(m["count"]),
        relative(m.m_hits),
        m.m_height.rolling(5).mean(),
        m.lock_ratio.rolling(5).mean(),
        relative(m.per_amount, 5),
        relative(m.per_amount),
        m.score.rolling(5).mean(),
        m.drop_share.rolling(5).mean(),
        m.follow.rolling(5, min_periods=3).mean(),
    ]
    return np.column_stack(columns)


def examples(x):
    """对每个训练信号日设置共同的成熟时点。任一账户未平仓时整日标签都不释放。"""
    n = len(x.days)
    last = np.arange(n) + 20
    counts = np.zeros(n, int)
    values = np.zeros((n, len(ACT)))
    for rank in range(2, 11):
        plan = core(x, ai=rank - 1, bi=rank - 1)
        assert rank > 1 and rank < 11
        variants = [adjust(plan, np.full(n, idx)) for idx in range(len(ACT))]
        one = np.zeros_like(plan)
        for t in np.flatnonzero(plan[:-1, SID]):
            fitted = np.zeros((2, len(ACT)))
            counts[t] += 1
            for idx, variant in enumerate(variants):
                one[t] = variant[t]
                for mode in (0, 1):
                    bought, sold, ret, _, done = isolated(x, one, t, mode)
                    if bought and not sold:
                        last[t] = n
                    elif sold:
                        exit_t = x.days.searchsorted(done)
                        assert x.days[exit_t] == done and exit_t >= t + 2
                        last[t] = max(last[t], exit_t)
                    fitted[mode, idx] = ret
                one[t] = 0
            if np.isfinite(fitted).all():
                np.testing.assert_allclose(
                    fitted[:, 2], fitted[:, 0] * 0.5, rtol=0, atol=1e-10
                )
            log = np.clip(np.log1p(fitted), -0.10, 0.10)
            utility = log + 0.5 * np.minimum(log, 0)
            values[t] += utility.mean(axis=0)
    dates = np.flatnonzero(counts)
    benefit = (values[:, 1:] - values[:, 0, None]) / counts.clip(1)[:, None]
    table = pd.DataFrame(
        dict(
            signal=x.days[dates],
            samples=counts[dates],
            release=[int(x.days[t]) if t < n else None for t in last[dates]],
        )
    )
    table[list(ACT[1:])] = benefit[dates]
    assert np.isfinite(benefit[(last < n) & (counts > 0)]).all()
    return counts, last, benefit, table


def fit(t, features, benefit, ix):
    """按训练期均值填补空缺，固定收缩。20 交易日分块聚合岭回归预测影响值。"""
    assert len(ix) >= 60 and max(ix) < t
    train = features[ix]
    center = np.nanmean(train, axis=0)
    sigma = np.nanstd(train, axis=0)

    def scale(X):
        z = np.nan_to_num((X - center) / np.maximum(sigma, 1e-6), nan=0.0)
        return np.clip(z, -3, 3)

    n = len(ix)
    matrix = np.column_stack([np.ones(n), scale(train)])
    test = np.r_[1.0, scale(features[t])]
    regular = np.diag(np.r_[0.0, np.full(len(test) - 1, n)])
    inverse = np.linalg.solve(matrix.T @ matrix + regular, np.eye(len(test)))
    beta = inverse @ matrix.T @ benefit[ix]
    residual = benefit[ix] - matrix @ beta
    groups, k = np.unique(ix // 20, return_inverse=True)
    influence = np.zeros((len(groups), 4))
    np.add.at(influence, k, (matrix @ inverse @ test)[:, None] * residual)
    se = np.sqrt(np.square(influence).sum(axis=0) * len(groups) / (len(groups) - 1))
    return test @ beta, se


def decide(t, feature, counts, release, labels):
    elapsed = np.flatnonzero((counts > 0) & (release < t))
    nearby = elapsed[elapsed >= t - 3 * 242]
    if len(nearby) < 60:
        return np.zeros(4), np.zeros(4), 0, 0, -1
    assert (release[elapsed] < t).all() and (t - elapsed > 20).all()
    broad, short = (fit(t, feature, labels, idx) for idx in (elapsed, nearby))
    pred = (broad[0] + short[0]) / 2
    # 两窗口高度相关，标准误保守地按完全正相关相加后除以二。
    error = (broad[1] + short[1]) / 2
    assert np.isfinite(pred + error).all()
    return pred, error, len(elapsed), len(nearby), release[elapsed].max()


def policy(x, count, release, labels, check=True):
    n = len(x.days)
    feature = snapshots(x.frame)
    decisions = {key: np.zeros(n, int) for key in MATRIX}
    data = []
    # 市场日历与 v4 市场门决定何时更新。不能根据其他名次未来的成交结果选择预测日。
    f = x.frame
    gate = np.where(
        f.above20 >= 0.5,
        (f.score >= 70) & (f["count"] >= 80),
        (f.advance > 0.5) & (f.market_vol > 1.1),
    )
    for t in np.flatnonzero(gate):
        pred, se, full, recent, end = decide(t, feature, count, release, labels)
        if check:
            small = snapshots(f.iloc[: t + 1])
            np.testing.assert_allclose(
                small, feature[: t + 1], equal_nan=True, atol=1e-12, rtol=0
            )
            seen = release[:t] < t
            partial = np.where(seen[:, None], labels[:t], np.nan)
            cut = decide(t, small, count[:t], release[:t], partial)
            np.testing.assert_allclose(cut[0], pred, rtol=0, atol=1e-12)
            np.testing.assert_allclose(cut[1], se, rtol=0, atol=1e-12)
        bounds = pred - se
        decisions["guarded"][t] = int(np.argmax(np.r_[0.0, bounds]))
        decisions["maximum"][t] = int(np.argmax(np.r_[0.0, pred]))
        values = {}
        for j, tag in enumerate(ACT[1:]):
            decisions[tag][t] = j + 1 if bounds[j] > 0 else 0
            values[tag] = pred[j]
            values[tag + "_se"] = se[j]
        data.append(
            dict(
                signal=x.days[t],
                training=full,
                recent=recent,
                allowed_through=x.days[end] if end >= 0 else None,
                chosen=ACT[decisions["guarded"][t]],
                unchecked=ACT[decisions["maximum"][t]],
                **values,
            )
        )
    return decisions, data


def assess(b, x, decisions):
    rows = []
    annual = []
    usage = []
    for rank in (1, *range(11, 21)):
        baseline = core(x, ai=rank - 1, bi=rank - 1)
        for key, actions in decisions.items():
            plan = adjust(baseline, actions)
            for lo, period in SLICES.items():
                for mode in ASSUME:
                    acc = simulate(x, plan, lo, mode=mode)
                    if rank == 1:
                        if period == "standard":
                            other = adjust(b.base, actions)
                            ref, _, _, _ = account(b.x, other, lo, mode)
                            np.testing.assert_allclose(
                                acc.nav, ref.nav, atol=1e-10, rtol=0
                            )
                            for yr in np.unique(acc.index // 10000):
                                annual.append(
                                    dict(
                                        code=key,
                                        mode=mode,
                                        year=yr,
                                        **window(
                                            acc, yr * 10000 + 101, yr * 10000 + 1231
                                        ),
                                    )
                                )
                        used = actions[-len(acc) :][acc.order.to_numpy() > 0]
                        usage.append(
                            dict(
                                code=key,
                                mode=mode,
                                period=period,
                                **{
                                    label: int((used == idx).sum())
                                    for idx, label in enumerate(ACT)
                                },
                            )
                        )
                    rows.append(
                        dict(
                            rank=rank, code=key, mode=mode, period=period, **window(acc)
                        )
                    )
    persist("selector_yearly", edge(pd.DataFrame(annual), ["year", "mode"]))
    persist("selector_usage", usage)
    return persist("selector", edge(pd.DataFrame(rows), ["rank", "mode", "period"]))


def main():
    print("研究约定", digest(HERE / "TRANSFER.md"), flush=True)
    b = full_book()
    x = universe(b, 20)
    count, release, labels, records = examples(x)
    persist("selector_training", records)
    actions, daily = policy(x, count, release, labels)
    persist("selector_signal", daily)
    print(
        "训练机会",
        count.sum(),
        "信号日",
        len(records),
        "预测日",
        len(daily),
        flush=True,
    )
    result = assess(b, x, actions)
    print(
        result.query("rank==1 and code in ['V4','guarded']")[
            ["period", "code", "mode", "w", "n", "gain", "dd", "diff_score"]
        ]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
