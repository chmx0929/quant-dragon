"""事后反事实对照。随机置换只用于检验，严禁当作可交易规则。"""

from __future__ import annotations
import numpy as np
from .engine import grid, SID, CAP, NORMAL, LOW
from .development import score
from .nested import fixed
from .revisit import full_book
from .validation import ASSUME, persist


def shuffle(b, trials=5000):
    x = b.x
    periods = {
        "full": 20170101,
        "standard": 20200101,
        "test": 20240101,
        "direct": 20250116,
    }
    starts = x.days.searchsorted(list(periods.values()))
    ends = np.full(len(starts), len(x.days))
    summary = []
    original = b.base
    # 在同一分支、同一日历年内置换状态。2025 年在直接竞价分界处另切一段。
    group = (
        (x.days // 10000) * 10
        + (original[:, SID] < 0).astype(int)
        + 2 * (x.days >= 20250116).astype(int)
    )
    buckets = [
        np.flatnonzero((group == tag) & (original[:, SID] != 0))
        for tag in np.unique(group)
    ]
    rng = np.random.default_rng(20261219)
    for code in ("L50", "H12", "L50H"):
        policy = b.plan(fixed()[code])
        stats = [
            grid(
                x.days,
                x.bars,
                np.stack([original, policy]),
                starts,
                ends,
                np.asarray([0, 1]),
            )
        ]
        for i in range(0, trials, 128):
            size = min(128, trials - i)
            plans = np.repeat(original[None], size, axis=0)
            for days in buckets:
                # 保留潜在信号总数与每组的状态组合，包括同一天发生的两种规则。
                # 是否有仓、能否实际申报及成交完全由置换后的账户重新决定。
                take = days[np.argsort(rng.random((size, len(days))), axis=1)]
                for idx in (CAP, NORMAL, LOW):
                    plans[:, days, idx] = policy[take, idx]
            stats.append(grid(x.days, x.bars, plans, starts, ends, np.asarray([0, 1])))
        results = np.concatenate(stats, axis=0)
        assert np.isfinite(results).all() and (results[..., 0] > 0).all()
        quality = score(results, ends - starts)
        for j, period in enumerate(periods):
            for m, mode in enumerate(ASSUME):
                returns = results[:, j, m, 0]
                obj = quality[:, j, m]
                for target, name in ((returns, "nav"), (obj, "score")):
                    null = target[2:]
                    summary.append(
                        dict(
                            code=code,
                            period=period,
                            mode=mode,
                            metric=name,
                            opportunities=int(np.sum(original[starts[j] :, SID] != 0)),
                            trials=trials,
                            base=target[0],
                            actual=target[1],
                            null05=np.quantile(null, 0.05),
                            null50=np.median(null),
                            null95=np.quantile(null, 0.95),
                            better=int((target[1] > null + 1e-11).sum()),
                            tie=int((abs(target[1] - null) <= 1e-11).sum()),
                            at_least=(1 + (null >= target[1] - 1e-11).sum())
                            / (trials + 1),
                        )
                    )
        print(code, flush=True)
    return summary


def missing(b, trials=5000):
    # 两账户共用相同的不可申报日。映射到前一日信号仅为模拟晨核取消，收盘判断不变。
    x = b.x
    defs = fixed()
    periods = {
        "full": 20170101,
        "standard": 20200101,
        "test": 20240101,
        "direct": 20250116,
    }
    starts = x.days.searchsorted(list(periods.values()))
    ends = np.full(len(starts), len(x.days))
    rng = np.random.default_rng(20261221)
    center = np.stack([b.base, b.plan(defs["L50H"])])
    rows = []
    for chance in (0.02, 0.05, 0.1, 0.2):
        out = []
        for i in range(0, trials, 96):
            size = min(96, trials - i)
            days_missed = rng.random((size, len(x.days))) < chance
            plans = np.tile(center, (size, 1, 1))
            mask = np.repeat(days_missed, 2, axis=0)
            plans[:, :-1, SID][mask[:, 1:]] = 0
            stat = grid(x.days, x.bars, plans, starts, ends, np.array([0, 1]))
            assert np.isfinite(stat).all() and (stat[..., 0] > 0).all()
            out.append(stat)
        data = np.concatenate(out, axis=0)
        rating = score(data, ends - starts)
        edge = rating[1::2] - rating[::2]
        logdiff = np.log(data[1::2, :, :, 0] / data[::2, :, :, 0])
        for j, period in enumerate(periods):
            for m, mode in enumerate(ASSUME):
                diff = logdiff[:, j, m]
                rows.append(
                    dict(
                        p_miss=chance,
                        period=period,
                        mode=mode,
                        trials=trials,
                        score_better=np.mean(edge[:, j, m] > 1e-10),
                        gain_better=np.mean(diff > 1e-10),
                        q05=np.quantile(diff, 0.05),
                        q50=np.median(diff),
                        q95=np.quantile(diff, 0.95),
                    )
                )
        print("缺晨核", chance, flush=True)
    return rows


if __name__ == "__main__":
    b = full_book()
    persist("shuffle", shuffle(b))
    persist("miss_rate", missing(b))
