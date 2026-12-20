"""参数附近的单项误差与联合误差。仅形成配对分布和不利尾部，不保存随机变体排行榜。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from . import auctionproof, credible, inputs, publication, storage
from . import engine as e
from . import rules as r

SEED = 2026122027
N = 4096
PRICE = (-10, -5, 0, 5, 10)
DAYS = (-1, 0, 1)
SCORE = (-5, -1, 0, 1, 5)
# k=0,1 为两侧，字段从 Rule 查名而不借助历史交易
AXES = [(k, "quotes", name, PRICE) for k in range(2) for name in ("lead", "br", "lift")]
AXES += [(0, "quotes", "bid_adj", PRICE)]
AXES += [(k, "times", name, DAYS) for k in range(2) for name in ("life", "life_b")]
AXES += [(0, "times", "extra", DAYS)]
AXES += [
    (0, "scores", name, SCORE)
    for name in ("hurdle", "edge", "strong", "surround", "weak")
]
FIELDS = ("gain", "dd", "win", "sharpe", "top1", "top3", "switch_buys", "extended")


def perturbations():
    choices = np.zeros((N, len(AXES)), np.int32)
    one = [np.zeros(len(AXES), np.int32)]
    desc = [dict(axis="base", side=-1, field="same", delta=0)]
    generator = np.random.default_rng(SEED)
    for j, (k, a, n, v) in enumerate(AXES):
        choices[:, j] = generator.choice(v, size=N)
        for delta in v:
            if not delta:
                continue
            step = np.zeros(len(AXES), np.int32)
            step[j] = delta
            one.append(step)
            desc.append(dict(axis=a, side=k, field=n, delta=delta))
    return choices, np.array(one), pd.DataFrame(desc)


def alternatives(original, q):
    # 未用到的规则不临时打开。折价不得小于 0，v4 两个分支仍不在平静时加价。
    models = np.repeat(original[None, :, :], len(q), axis=0)
    for j, (side, _, field, _) in enumerate(AXES):
        prior = r.Rule(*original[side])
        if (field == "lift" and not prior.wait) or (
            field == "weak" and prior.style != 12
        ):
            continue
        if field == "bid_adj" and not prior.parallel:
            continue
        col = r.Rule._fields.index(field)
        models[:, side, col] += q[:, j]
        if field in ("br", "bid_adj"):
            models[:, side, col] = np.maximum(models[:, side, col], 0)
    return models


@njit(cache=True, parallel=True)
def kernel(t, feed, banks, choices, models, lo, mode, lag, ev):
    values = np.empty((len(models), e.NSTAT))
    dy = np.empty((0, 0))
    logs = np.empty((0, 0, 0))
    path = np.empty(0)
    for j in prange(len(models)):
        # 账户参数在这一组内恒定，只允许原本的调拨时点按历史改变资金。
        policies = np.empty((len(banks), 2, models.shape[2]), np.int32)
        for i in range(len(banks)):
            policies[i, :, :] = models[j, :, :]
        e.trade(
            inputs.Feed(t, feed[0], feed[1], feed[2], feed[3], feed[4]),
            policies,
            banks,
            choices,
            lo,
            len(t.day),
            mode,
            lag,
            ev,
            values[j],
            dy,
            logs,
            logs,
            path,
        )
    return values


def distribution(x, ref):
    for name in FIELDS:
        c = e.FIELDS.index(name)
        y = x[:, c] if ref is None else x[:, c] - ref[:, c]
        pts = np.quantile(y, [0.05, 0.25, 0.50, 0.75, 0.95])
        yield dict(
            metric=name,
            n=len(y),
            p05=pts[0],
            p25=pts[1],
            median=pts[2],
            p75=pts[3],
            p95=pts[4],
            up=(y > 1e-10).mean(),
            down=(y < -1e-10).mean(),
            same=(abs(y) <= 1e-10).mean(),
        )


def run(data):
    src = credible.strict(data)
    models = auctionproof.policies(data)
    chosen = {k: models[k] for k in publication.CORE}
    q, one, desc = perturbations()
    groups = ["times", "quotes", "scores", "all"]
    rows = [one] + [
        q * np.array([int(s == a or s == "all") for k, a, n, d in AXES], np.int32)
        for s in groups
    ]
    jitter = np.concatenate(rows)
    effects = []
    intervals = []
    flags = []
    for label, sample, mode in [
        ("main", data, "matched"),
        ("strict", src, "matched"),
        ("strict_late", src, "joint_late"),
    ]:
        values = {}
        for k, p in chosen.items():
            left, right, cash, idx = r.book(data.t, p)
            assert (left == left[0]).all() and (right == right[0]).all()
            base = np.stack([left[0], right[0]])
            ms = alternatives(base, jitter)
            x = kernel(
                sample.t,
                sample.feed[1:],
                cash,
                idx,
                ms,
                data.lo(),
                *e.mode_arg(mode),
                e.faults(data.t),
            )
            np.testing.assert_allclose(
                x[0], e.run(sample, p, mode=mode)[0].to_numpy(), atol=1e-10
            )
            # 一行联合扰动用完整账户复核。校验资金生效历史、调拨及下单。
            u, v = [r.Rule(*(int(z) for z in row)).checked() for row in ms[-1]]
            shifted = {d: r.Plan(u, v, b.funds) for d, b in r.items(p)}
            np.testing.assert_allclose(
                x[-1], e.run(sample, shifted, mode=mode)[0].to_numpy(), atol=1e-10
            )
            effects.append(
                pd.concat(
                    [desc, pd.DataFrame(x[: len(desc)], columns=e.FIELDS)], axis=1
                ).assign(tag=k, source=label)
            )
            values[k] = x
        for k, x in values.items():
            for i, group in enumerate(groups):
                take = slice(len(one) + i * N, len(one) + (i + 1) * N)
                y = x[take]
                for against in ("level", "self", *publication.CORE[:6], "L35_hold"):
                    if against == k:
                        continue
                    ref = (
                        None
                        if against == "level"
                        else np.broadcast_to(x[0], y.shape)
                        if against == "self"
                        else values[against][take]
                    )
                    info = dict(source=label, tag=k, against=against, group=group)
                    for row in distribution(y, ref):
                        intervals.append(dict(**info, **row))
                    if ref is not None:
                        positive = (
                            (y[:, 0] > ref[:, 0] + 1e-10).astype(int)
                            + (y[:, 1] < ref[:, 1] - 1e-10).astype(int)
                            + (y[:, 2] > ref[:, 2] + 1e-10).astype(int)
                            + (y[:, 4] > ref[:, 4] + 1e-10).astype(int)
                        )
                        flags.append(
                            dict(
                                **info,
                                n=N,
                                any=(positive >= 1).mean(),
                                three=(positive >= 3).mean(),
                                all=(positive == 4).mean(),
                            )
                        )
        print("配对扰动", label, len(chosen), len(jitter), flush=True)
    direct = storage.get("auctionproof", "summary")
    direct = direct[
        (direct.proof == "volume")
        & (direct["mode"] == "direct")
        & ~direct.reject_titles
    ].set_index("tag")
    one_at_a_time = pd.concat(effects, ignore_index=True)
    fresh = one_at_a_time[
        (one_at_a_time.source == "strict") & (one_at_a_time.axis == "base")
    ].set_index("tag")
    np.testing.assert_allclose(
        fresh[e.FIELDS], direct.loc[fresh.index, e.FIELDS], atol=1e-9
    )
    recipe = pd.DataFrame(q, columns=[str(i) + "_" + n for i, k, n, v in AXES])
    return dict(
        jitter=recipe,
        one=one_at_a_time,
        intervals=pd.DataFrame(intervals),
        paired=pd.DataFrame(flags),
    )
