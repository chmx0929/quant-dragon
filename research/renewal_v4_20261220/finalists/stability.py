"""参数邻域、相同起止日直接比较与成对重抽，不向策略传回结果。"""

from __future__ import annotations

import numpy as np
from scipy.stats import beta

from .. import common as c
from .. import pair, resample, rules, secondary, sensitivity
from ..inputs import OLD
from . import grid
from . import library as lib


def paths_compare(paths, out):
    for (b, days, style), d in paths.groupby(["start", "days", "style"], sort=False):
        z = {
            k: v.sort_values("first").reset_index(drop=True)
            for k, v in d.groupby("tag", sort=False)
        }
        for k, h in z.items():
            assert len(h) == (887 if b == lib.CUTS[0] else 456) - days + 1
            for ref in lib.BENCH:
                if k == ref:
                    continue
                a = z[ref]
                np.testing.assert_array_equal(h["first"], a["first"])
                g = h.gain - a.gain
                out["rolling"].append(
                    dict(
                        tag=k,
                        start=b,
                        days=days,
                        style=style,
                        ref=ref,
                        n=len(h),
                        above=(g > 1e-9).mean(),
                        tie=(abs(g) <= 1e-9).mean(),
                        min_gain=h.gain.min(),
                        median=h.gain.median(),
                        low=g.min(),
                        gap=g.median(),
                        dd_lower=(h.dd < a.dd - 1e-9).mean(),
                        max_dd=h.dd.max(),
                        sr_more=(h.sharpe > a.sharpe + 1e-9).mean(),
                        trio=(
                            (g > 1e-9) & (h.dd <= a.dd + 1e-9) & (h.win >= a.win - 1e-9)
                        ).mean(),
                    )
                )


def boots(b, panels, out):
    keys = [k for k, _, _ in panels]
    ys = [c.simulate(s, k, p, b)[1] for k, s, p in panels]

    def get(x):
        return np.stack([y[x].to_numpy() for y in ys])

    nav = get("nav")
    pnl = nav / np.column_stack([np.ones(len(nav)), nav[:, :-1]]) - 1
    n, w, h = get("n"), get("win"), get("held").T
    m = pnl.shape[1]
    axis = np.arange(m + 1, dtype=np.int32)
    real = resample.calc(axis, axis[:-1][None, :], pnl, n, w)[:, 0]
    for j, k in enumerate(keys):
        win = w[j].sum()
        size = n[j].sum()
        assert 0 < win < size and abs(win / size - real[j, 3]) < 1e-11
        out["intervals"].append(
            dict(
                tag=k,
                start=b,
                w=win,
                n=size,
                win=win / size,
                lo=beta.ppf(0.025, win, size - win + 1),
                hi=beta.ppf(0.975, win + 1, size - win),
            )
        )
    for days in (5, 10, 20, 40, 0):
        cuts = axis if days else resample.episodes(h)
        cnt = len(cuts) - 1
        ids = (
            resample.blocks(m, days, b)
            if days
            else np.random.default_rng(resample.SEED + b).integers(
                0, cnt, (resample.DRAWS, cnt), dtype=np.int32
            )
        )
        z = resample.calc(cuts, ids, pnl, n, w)
        for j, k in enumerate(keys):
            for ref in lib.BENCH:
                if k == ref:
                    continue
                i = keys.index(ref)
                diff = z[j] - z[i]
                for u, measure in enumerate(("log", "sharpe", "dd", "win")):
                    cut = diff[:, u]
                    cut = cut[np.isfinite(cut)]
                    lo, med, hi = np.quantile(cut, [0.025, 0.50, 0.975])
                    out["bootstrap"].append(
                        dict(
                            tag=k,
                            ref=ref,
                            start=b,
                            block=days,
                            units=cnt,
                            metric=measure,
                            n=len(cut),
                            observed=real[j, u] - real[i, u],
                            low=lo,
                            median=med,
                            high=hi,
                            ahead=((cut < -1e-10) if u == 2 else (cut > 1e-10)).mean(),
                        )
                    )
        print("成对区间", b, days, flush=True)


def perturb(s, k, p, b, q):
    if k in OLD:
        return sensitivity.roll(s, k, p, b, q)
    choices = []
    for leg in (0, 1):
        seq = np.flatnonzero((s.t.code >= 0) & (s.t.leg == leg))
        rows = {pair.active(p, s, i) for i in seq}
        assert len(rows) == 1
        choices.append(sensitivity.jitter(next(iter(rows)), q))
    x = np.stack(choices, axis=1)
    arms = np.ascontiguousarray(x[:, :, :58].reshape(len(q), 2, 2, 29))
    funds = np.ascontiguousarray(x[:, :, 58:])
    for i in (0, len(q) - 1):
        for j in (0, 1):
            assert np.array_equal(rules.vector(rules.parse(x[i, j])), x[i, j])
    return secondary.batch(s, (arms, funds), b)


def neighbors(b, panels, out):
    # 按调价、期限和共同扰动分组。FR 随时间选参，单列它的前向成绩。
    for mask, q in sensitivity.keypoints():
        for amount in [0] if mask != "joint" else [0, -3, 3]:
            values = {}
            for k, s, p in panels:
                if k == "FR":
                    continue
                x = sensitivity.alter(s, amount) if amount else s
                if k in lib.NEW and amount:
                    x = grid.factors(x)
                values[k] = perturb(x, k, p, b, q)
            for k, z in values.items():
                g, dd, win, n, sr = z[:, :5].T
                info = dict(tag=k, start=b, mask=mask, mood=amount)
                out["jitter"].append(
                    dict(
                        **info,
                        trials=len(g),
                        g05=np.quantile(g, 0.05),
                        g50=np.median(g),
                        g95=np.quantile(g, 0.95),
                        worst=g.min(),
                        dd50=np.median(dd),
                        dd95=np.quantile(dd, 0.95),
                        dd_max=dd.max(),
                        w05=np.quantile(win, 0.05),
                        w50=np.median(win),
                        sr05=np.quantile(sr, 0.05),
                        sr50=np.median(sr),
                    )
                )
                for ref in lib.BENCH:
                    if ref == k:
                        continue
                    a = values[ref]
                    gap = g - a[:, 0]
                    out["relative"].append(
                        dict(
                            **info,
                            ref=ref,
                            trials=len(g),
                            gain=(gap > 1e-9).mean(),
                            sr=(sr > a[:, 4] + 1e-9).mean(),
                            dd=(dd < a[:, 1] - 1e-9).mean(),
                            win=(win > a[:, 2] + 1e-9).mean(),
                            med=np.median(gap),
                            q05=np.quantile(gap, 0.05),
                        )
                    )
    print("参数扰动", b, flush=True)


def run(data, config, paths):
    out = c.collection()
    src = c.strict(data)
    panels = list(lib.books(src, config))
    paths_compare(paths, out)
    for b in lib.CUTS:
        neighbors(b, panels, out)
        boots(b, panels, out)
    return c.join(out)
