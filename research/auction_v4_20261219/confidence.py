"""对同一日的已实现账户收益共同分块，检验单个信号和多种方案择优的差异。"""

from __future__ import annotations
from itertools import product
import numpy as np
from numba import njit, prange

from . import exposure, activity, local, balance, style, feedback, range_fit
from .config import grid, states, MODES, STARTS, CUT, DIRECT, write
from .resilience import scenarios, SEED
from .uncertainty import monthly, logret, replicate
from .guarded import History, TESTS, march, EMPTY, BASE
from .balance import MAIN, ROUTES, weighted


@njit(cache=True, parallel=True)
def ranges(days, bars, p, cool, calm, flags, z, choices, lo, mode, rule, chunk, months):
    y = np.zeros((len(choices), months))
    for i in prange(len(choices)):
        plan = range_fit.action(p, flags, z, choices[i])
        f = march(days, bars, plan, cool, calm, lo, len(days), rule, mode, EMPTY)
        v = 1.0
        for j in range(len(f)):
            y[i, chunk[j]] += np.log(f[j, 0] / v)
            v = f[j, 0]
    return y


def sets(a):
    result = {}
    for maker in (
        exposure.options,
        activity.plans,
        local.plans,
        balance.plans,
        style.plans,
        feedback.plans,
    ):
        family = maker.__module__.split(".")[-1]
        options, _ = maker(a)
        for key, k in options.items():
            result[family + "_" + key] = k
    return result


def paths(a, options, bundle, s, mode):
    lo = a.days.searchsorted(s)
    chunk = np.unique(a.days[lo:] // 100, return_inverse=True)[1].ravel()
    m = 1 + chunk.max()
    code = MODES.index(mode)

    def totals(f):
        return np.bincount(chunk, weights=logret(f), minlength=m)

    base = totals(a.run(s, BASE, mode))
    sales = monthly(a.days, a.x.bars, a.p, states(a.x), grid(), lo, code, chunk, m)
    movements = ranges(
        a.days,
        a.x.bars,
        a.p,
        a.cool,
        a.calm,
        *range_fit.conditions(a),
        range_fit.grid(),
        lo,
        code,
        np.array(BASE),
        chunk,
        m,
    )
    for y in (sales[0], movements[0]):
        np.testing.assert_allclose(y, base, rtol=1e-11, atol=1e-11)
    quotes = [
        totals(a.run(s, rule, mode)) for name, rule in TESTS.items() if name != "v4"
    ]
    sizing = [
        totals(weighted(a, w).run(s, r, mode))
        for w in options.values()
        for r in ROUTES.values()
    ]
    names = [key for key in bundle if key != "v4"]
    tests = [totals(bundle[key][0].run(s, bundle[key][1], mode)) for key in names]
    for row in tests:
        assert any(np.allclose(row, d, rtol=1e-10, atol=1e-11) for d in sizing)
    diffs = np.vstack([sales[1:], movements[1:], quotes, sizing]) - base
    first = len(diffs) - len(sizing)
    observed = np.vstack(tests) - base
    for matrix in (diffs, observed):
        matrix[np.abs(matrix) < 1.0e-11] = 0.0
    return names, diffs, first, observed


def family(a, options, bundle, s, mode, draws=8192):
    names, raw, first, targets = paths(a, options, bundle, s, mode)
    return maximum(names, raw, first, targets, s, mode, draws)


def maximum(names, raw, first, targets, s, mode, draws):
    data = np.vstack([raw, targets])
    rows = []
    for n in (1, 3, 6):
        z = np.add.reduceat(data, np.arange(0, data.shape[1], n), axis=1)
        norm = np.sqrt((z * z).sum(axis=1))
        z /= np.maximum(norm, 1e-14)[:, None]
        score = z[-len(names) :].sum(axis=1)
        nb = z.shape[1]
        if nb <= 12:
            signs = np.array(list(product([-1.0, 1.0], repeat=nb)))
            pad = 0
        else:
            rng = np.random.default_rng(SEED + s + n)
            signs = rng.choice([-1.0, 1.0], (draws, nb))
            pad = 1
        all_max = []
        size_max = []
        single = []
        for k in range(0, len(signs), 192):
            samples = signs[k : k + 192] @ z.T
            all_max.append(samples[:, : len(raw)].max(axis=1))
            size_max.append(samples[:, first : len(raw)].max(axis=1))
            single.append(samples[:, len(raw) :])
        max_all = np.concatenate(all_max)
        max_size = np.concatenate(size_max)
        dist = np.vstack(single)
        for i, tag in enumerate(names):

            def tail(t):
                return (pad + (t >= score[i] - 1.0e-10).sum()) / (pad + len(t))

            one, p, q = tail(dist[:, i]), tail(max_size), tail(max_all)
            assert one <= p <= q
            rows.append(
                dict(
                    start=s,
                    mode=mode,
                    tag=tag,
                    block=n,
                    months=data.shape[1],
                    blocks=nb,
                    draws=len(signs),
                    all_rules=len(raw),
                    sizing=len(raw) - first,
                    nonzero=(norm[: len(raw)] > 1.0e-11).sum(),
                    relative=np.expm1(targets[i].sum()),
                    stat=score[i],
                    single=one,
                    sizes=p,
                    maximum=q,
                )
            )
    return rows


def intervals(a, bundle, s, mode, draws=8192):
    ref = a.run(s, BASE, mode)
    out = []
    for key, (b, r, k) in bundle.items():
        if key == "v4":
            continue
        alt = b.run(s, r, mode)
        daily = np.column_stack((logret(ref), logret(alt)))
        sales = np.column_stack((ref[:, 3], alt[:, 3]))
        wins = np.column_stack((ref[:, 4], alt[:, 4]))
        for length in (21, 63, 126):
            rng = np.random.default_rng(SEED + s + length)
            m = len(daily)
            pick = rng.integers(0, m, (draws, (m + length - 1) // length))
            z = replicate(daily, sales, wins, pick, length)
            rec = dict(
                start=s,
                mode=mode,
                tag=key,
                days=length,
                draws=len(z),
                relative=alt[-1, 0] / ref[-1, 0] - 1,
                higher=np.mean(z[:, 0] > 1.0e-10),
                lower_dd=np.mean(z[:, 1] < -1.0e-10),
                larger_dd=np.mean(z[:, 1] > 1.0e-10),
                joint=np.mean(
                    (z[:, 0] > 1.0e-10) & (z[:, 1] <= 1.0e-10) & (z[:, 2] >= -1.0e-10)
                ),
            )
            for i, col in enumerate(("gain", "dd", "win")):
                q = np.nanquantile(z[:, i], [0.025, 0.5, 0.975])
                for name, x in zip(("low", "median", "high"), q):
                    rec[col + "_" + name] = x
            out.append(rec)
    return out


def evaluate():
    res, boot = [], []
    for early in (False, True):
        a = History(early)
        bundle = scenarios(a)
        options = sets(a)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for mode in (
                ("matched", "direct", "miss") if s in (MAIN, CUT) else ("matched",)
            ):
                if s in (MAIN, CUT, DIRECT, 20110101) and mode != "miss":
                    res += family(a, options, bundle, s, mode)
                boot += intervals(a, bundle, s, mode)
    u = write("confidence_multiple", res)
    v = write("confidence_blocks", boot)
    print(
        u[(u.start == MAIN) & (u["mode"] == "matched") & (u.block == 3)][
            ["tag", "all_rules", "sizing", "relative", "single", "sizes", "maximum"]
        ]
        .round(4)
        .to_string(index=False)
    )
    print(
        v[(v.start == MAIN) & (v["mode"] == "matched") & (v.days == 63)][
            ["tag", "gain_low", "gain_high", "higher", "larger_dd", "joint"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
