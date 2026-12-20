"""按相邻两次收盘可调拨日分段。将标的选择、成交、比例调整对净值的作用逐段分开。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po

from . import design as d
from . import extended as ext
from . import funds

PIN = "067d73c89c93e303f13fb887729a36ce002aeeb5fe18f0e861e190b9625986f6"
SEED = 213372607
REPS = 4096
CASES = ("matched", "joint", "late", "joint_late")
COLS = ("gain", "dd", "win", "n", "sharpe", "vol", "mean_gross")


@njit(cache=True, parallel=True)
def rerun(x, y, moves, choices):
    results = np.empty((len(choices), 7))
    for j in prange(len(choices)):
        targets = np.full(len(x), 0.5)
        for i in range(len(moves)):
            targets[moves[i]] = choices[j, i]
        _, metrics = po.assemble(x, y, targets, True, False)
        for k, n in enumerate((0, 1, 2, 3, 6, 5, 7)):
            results[j, k] = metrics[n]
    return results


def outputs(results):
    return dict(zip(COLS, results, strict=True))


def shuffle(selected, dates):
    rng = np.random.default_rng(SEED)
    shifts = np.stack([np.roll(selected, j) for j in range(1, len(selected))])
    samples = np.empty((REPS, len(selected)))
    for year in np.unique(dates // 10000):
        mask = dates // 10000 == year
        order = np.argsort(rng.random((REPS, mask.sum())), axis=1)
        samples[:, mask] = selected[mask][order]
    np.testing.assert_allclose(
        np.sort(samples, axis=1), np.repeat(np.sort(selected)[None, :], REPS, axis=0)
    )
    return shifts, samples


def account(env, tag, mode, history, base="equal"):
    g, metrics, x, y = env.pair(tag, mode=mode)
    days = g.index.to_numpy(int)
    moves = np.flatnonzero((g.held == 0) & (g.orders > 0))
    moves = moves[moves + 1 < len(days)]
    ends = np.r_[moves[1:], len(days) - 1]
    choice = g.target.iloc[moves].to_numpy()
    np.testing.assert_array_equal(g.reset.iloc[moves + 1], 1.0)
    if base == "equal":
        reference = np.full(len(moves), 0.5)
    else:
        other, _, a, b = env.pair(base, mode=mode)
        np.testing.assert_array_equal(a, x)
        np.testing.assert_array_equal(b, y)
        reference = other.target.iloc[moves].to_numpy()
    left = x[ends, 0] / x[moves, 0] - 1
    right = y[ends, 0] / y[moves, 0] - 1
    actual = choice * left + (1 - choice) * right
    control = reference * left + (1 - reference) * right
    delta = np.log1p(actual) - np.log1p(control)
    np.testing.assert_allclose(
        g.nav.iloc[ends].to_numpy() / g.nav.iloc[moves].to_numpy() - 1,
        actual,
        atol=1e-10,
    )
    growth = np.log1p(metrics["gain"])
    np.testing.assert_allclose(growth, np.log1p(actual).sum(), atol=1e-10)
    shared = dict(tag=tag, base=base, mode=mode)
    test = [choice, reference]
    labels = ["actual", "control"]
    for count in [1, 2, 3, 5]:
        for sign, goal in [(1, "best"), (-1, "worst")]:
            ids = np.argsort(-sign * delta, kind="stable")[:count]
            revert = choice.copy()
            take = ids[delta[ids] * sign > 1e-11]
            revert[take] = reference[take]
            test.append(revert)
            labels.append(goal + str(count))
    # 每次只撤销一次实际的调拨差异，其余历史按原规则复位。
    mask = np.tile(choice, (len(choice), 1))
    np.fill_diagonal(mask, reference)
    cuts = len(test)
    if base == "equal":
        shift, samples = shuffle(choice, days[moves])
        trials = np.vstack([test, mask, shift, samples])
    else:
        trials = np.vstack([test, mask])
    result = rerun(x, y, moves, trials)
    np.testing.assert_allclose(result[0], [metrics[k] for k in COLS], atol=1e-10)
    np.testing.assert_allclose(
        np.log1p(result[1, 0]), np.log1p(control).sum(), atol=1e-10
    )
    if base != "equal":
        np.testing.assert_allclose(result[1, 0], other.nav.iloc[-1] - 1, atol=1e-9)
    gains = np.log1p(result[:, 0])
    np.testing.assert_allclose(
        gains[cuts : cuts + len(moves)], growth - delta, atol=1e-10
    )
    for k, v in enumerate(labels):
        history["resets"].append(
            dict(**shared, trial=v, log_delta=gains[k] - gains[1], **outputs(result[k]))
        )
    for i, (start, end) in enumerate(zip(moves, ends, strict=True)):
        history["episodes"].append(
            dict(
                **shared,
                day=days[start],
                end=days[end],
                target=choice[i],
                reference=reference[i],
                left=left[i],
                right=right[i],
                actual=actual[i],
                control=control[i],
                delta=delta[i],
                **outputs(result[i + cuts]),
            )
        )
    history["change"].append(
        dict(
            **shared,
            resets=len(choice),
            different=int((abs(choice - reference) > 1e-10).sum()),
            benefit=int((delta > 1e-10).sum()),
            cost=int((delta < -1e-10).sum()),
            delta=delta.sum(),
            positive=delta[delta > 0].sum(),
            top1=delta.max(),
            top2=np.sort(delta)[-2:].sum(),
            top3=np.sort(delta)[-3:].sum(),
            negative=delta[delta < 0].sum(),
            best=days[moves[delta.argmax()]],
            worst=days[moves[delta.argmin()]],
            **outputs(result[0]),
        )
    )
    if base == "equal":
        for name, v in [
            ("shift", result[cuts + len(moves) : -REPS]),
            ("within_year", result[-REPS:]),
        ]:
            entry = dict(**shared, trial=name, days=len(choice), n_trials=len(v))
            for col in ("gain", "dd", "win", "sharpe", "vol"):
                k = COLS.index(col)
                diff = (v[:, k] - result[0, k]) * (-1 if col in ["dd", "vol"] else 1)
                entry.update(
                    {
                        col + "_better": (diff > 1e-10).mean(),
                        col + "_tied": (abs(diff) <= 1e-10).mean(),
                        col + "_median": np.median(v[:, k]),
                        col + "_q05": np.quantile(v[:, k], 0.05),
                        col + "_q95": np.quantile(v[:, k], 0.95),
                    }
                )
            history["shuffle"].append(entry)


def run(env):
    d.verify("WEIGHT_PLAN.md", PIN)
    bank, _ = funds.attach(env)
    history = defaultdict(list)
    keys = (*funds.BASES, "Q_KK_drift", "Q_GK_drift", *bank)
    for i, tag in enumerate(keys):
        if i % 15 == 0:
            print("调拨差额", i, tag, flush=True)
        for mode in CASES:
            account(env, tag, mode, history)
            if tag in ("P_10_25_75", "P_10_50_75"):
                for n in [5, 20]:
                    account(env, tag, mode, history, tag.replace("P_10_", f"P_{n}_"))
    data = {k: pd.DataFrame(x) for k, x in history.items()}
    z = data["change"]
    f = z[(z.base == "equal") & (z["mode"] == "matched")].set_index("tag")
    vals = ["gain", "dd", "win", "sharpe"]
    np.testing.assert_allclose(f[vals], ext.overview().loc[f.index, vals], atol=1e-9)
    return data, {"episodes"}
