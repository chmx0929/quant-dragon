"""同一批月份冲击同时施加到交易、报价和仓位选择，记录各尝试族的尾部比例。"""

from copy import copy
from itertools import product
import numpy as np
from numba import njit, prange

from . import partial, refresh, reoffer, proxy
from .config import STARTS, CUT, DIRECT, write, table, MODES
from .confidence import paths, sets, maximum, intervals
from .resilience import scenarios
from .balance import MAIN, weighted
from .guarded import History, BASE
from .uncertainty import logret
from .single import strategies
from .single_stress import baseline
from .exposure import scale


@njit(cache=True, parallel=True)
def partial_paths(days, bars, p, f, m, lo, rules, mode, shock, month, n):
    z = np.zeros((len(rules), n))
    for i in prange(len(rules)):
        path = partial.account(
            days, bars, p, f, m, lo, len(days), rules[i], mode, shock
        )
        v = 1.0
        for j in range(len(path)):
            z[i, month[j]] += np.log(path[j, 0] / v)
            v = path[j, 0]
    return z


def combined(a, s, mode, partial_data, config, extras, early):
    bundle = baseline(a, s)
    tags = [t for t in bundle if t != "v4"]
    _, raw0, _, _ = paths(a, config, scenarios(a), s, mode)
    lo = a.days.searchsorted(s)
    months = np.unique(a.days[lo:] // 100, return_inverse=True)[1].ravel()
    n = months.max() + 1

    def profit(x, rule):
        return np.bincount(months, logret(x.run(s, rule, mode)), minlength=n)

    orig = profit(a, BASE)
    _, p, f, m = partial_data
    movements = partial_paths(
        a.days,
        a.x.bars,
        p,
        f,
        m,
        lo,
        partial.choices(),
        MODES.index(mode),
        partial.EMPTY,
        months,
        n,
    )
    np.testing.assert_allclose(movements[0], orig, atol=1e-11)
    others = [profit(weighted(a, w), BASE) for w in extras.values()]
    fresh = table("peer_refresh_early" if early else "peer_refresh")
    b = copy(a)
    for _, _, _, flag in refresh.gates(a, fresh):
        for option in ("mild", "half", "skip", "shade"):
            b.p = a.p.copy()
            if option == "skip":
                b.p[flag, 0] = 0.0
            elif option == "shade":
                b.p[flag, 1] -= 50.0
            else:
                b.p[flag, 5:7] *= 0.5 if option == "half" else 0.75
            others.append(profit(b, BASE))
    quotes = []
    b = copy(a)
    for key, flag in reoffer.choices(a).items():
        b.calm = flag
        for bp, wait in product(reoffer.STEPS, (1, 2)):
            if key in ("base", "all") or bp in (0, 1, 15, 25, 35):
                quotes.append(profit(b, reoffer.policy(bp, wait)))
    single = strategies(a, s)
    local = [profit(b, r) for tag, (b, r, k) in single.items() if tag != "v4"]
    # 提前登记的单笔候选及其报价、仓位扰动。不剔除产生相同路径的重复候选。
    from .feedback import feedback, signal
    from .balance import clipped
    from .exposure import stock

    z = clipped(stock(a, 14)[0].atr.to_numpy())
    g = feedback(a)
    for length, w, cap in product(
        (10, 15, 20, 25, 30), (0.25, 0.5, 0.75), (0.9, 0.95, 1.0)
    ):
        mask = signal(a.days, g, n=length) > 0
        b = weighted(a, scale(cap * np.where(mask, 1 + w * (z - 1), 1.0)))
        for premium in (15, 20, 25, 30, 35):
            local.append(profit(b, reoffer.policy(premium, 2)))
    first = len(raw0) + len(movements) - 1 + len(others)
    matrices = np.vstack(
        [raw0, np.vstack([movements[1:], others, quotes, local]) - orig]
    )
    targets = np.vstack([profit(bundle[key][0], bundle[key][1]) for key in tags]) - orig
    for y in (matrices, targets):
        y[abs(y) < 1.0e-11] = 0.0
    for row in targets:
        assert np.any(np.all(np.abs(matrices[first:] - row) < 1.0e-10, axis=1))
    rows = maximum(tags, matrices, first, targets, s, mode, 8192)
    for rec in rows:
        rec["limited_rules"] = rec.pop("sizing")
        rec["limited"] = rec.pop("sizes")
        rec.update(
            previous=len(raw0),
            partial=len(movements) - 1,
            proxies=len(extras),
            rotation=len(others) - len(extras),
            offers=len(quotes),
            budget=len(local),
        )
    return rows


def evaluate():
    multiple, blocks = [], []
    for early in (False, True):
        a = History(early)
        d = partial.samples(early)
        config = sets(a)
        extra = proxy.plans(a)[0]
        for s in STARTS[-1:] if early else STARTS[:-1]:
            bundle = baseline(a, s)
            for mode in (
                ("matched", "open", "direct", "miss")
                if s in (MAIN, CUT)
                else ("matched",)
            ):
                if (s in (MAIN, DIRECT, CUT, 20110101) and mode == "matched") or (
                    s == MAIN and mode == "open"
                ):
                    multiple += combined(a, s, mode, d, config, extra, early)
                blocks += intervals(a, bundle, s, mode)
    write("single_blocks", blocks)
    z = write("single_multiple", multiple)
    print(
        z[z.start.eq(MAIN) & z.block.eq(3)][
            ["tag", "mode", "relative", "single", "limited", "maximum", "all_rules"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
