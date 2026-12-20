"""沿信号日切换单项规则。每个排列重新走现金与持仓，加入未在原路径成交的候选。"""

from __future__ import annotations

from math import factorial, log

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220.inputs import Feed

from . import ablate, catalog, inputs, storage
from . import account as e
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

DRAWS = 1024
SEED = 31415


@njit(cache=True, parallel=True)
def sequence(t, sig, book, w, lo, ev, paths, begin, off_idx, on_idx):
    n = paths.shape[1]
    out = np.empty((len(paths), n, 3))
    d = np.empty((0, 0))
    b = np.empty((0, 0, 0))
    z = np.empty(0)
    for j in prange(len(paths)):
        feed = Feed(t, sig[0], sig[1], sig[2], sig[3], sig[4])
        stats = np.empty(e.NSTAT)
        active = off_idx.copy()
        x = log(1.0 + begin[0])
        y = begin[1]
        v = begin[2]
        for k in range(n):
            i = paths[j, k]
            active[i] = on_idx[i]
            e.trade(feed, book, w, active, lo, len(t.day), 0, 0, ev, stats, d, b, b, z)
            val = log(1.0 + stats[0])
            out[j, k, 0] = val - x
            out[j, k, 1] = stats[1] - y
            out[j, k, 2] = stats[2] - v
            x, y, v = val, stats[1], stats[2]
    return out


def changes(src, name, plan, b, kind, old, draws, bag):
    passive = e.run(src, old, b)[0]
    full = e.run(src, plan, b)[0]
    passive_set, off_idx = r.book(src.t, old)
    active_set, on_idx = r.book(src.t, plan)
    choices = np.vstack([passive_set, active_set])
    on_idx += len(passive_set)
    base = passive.iloc[:3].to_numpy(float)
    gains = sequence(
        src.t,
        src.feed[1:],
        *e.split(choices),
        src.lo(b),
        e.faults(src.t),
        draws,
        base,
        off_idx,
        on_idx,
    )
    delta = np.array(
        [
            np.log((1 + full.gain) / (1 + passive.gain)),
            full.dd - passive.dd,
            full.win - passive.win,
        ]
    )
    np.testing.assert_allclose(
        gains.sum(axis=1), np.tile(delta, (len(draws), 1)), atol=1e-9, rtol=0.0
    )
    idx = draws[0].argsort()
    days = np.sort(draws[0])
    # 对齐到原始信号日。两两反向排列共享随机顺序，误差按排列对计算。
    aligned = np.take_along_axis(gains, np.argsort(draws, axis=1)[:, :, None], axis=1)
    n = len(draws) // 2
    pair = (aligned[:n] + aligned[n:]) * 0.5
    estimates = pair.mean(axis=0)
    sem = pair.std(axis=0, ddof=1) / np.sqrt(n)
    np.testing.assert_allclose(estimates.sum(axis=0), delta, atol=1e-9)
    key = dict(tag=name, start=b, change=kind)
    first = estimates[:, 0]
    pos = np.sort(first[first > 1.0e-10])[::-1]
    negative = first[first < -1.0e-10]
    for k, s in enumerate(days):
        x = estimates[k]
        bag["signals"].append(
            dict(
                **key,
                signal=src.days[s],
                symbol=src.names[src.t.code[s]],
                marginal=x[0],
                error=sem[k, 0],
                dd=x[1],
                win=x[2],
                low=aligned[:, k, 0].min(),
                high=aligned[:, k, 0].max(),
                active=(abs(aligned[:, k, 0]) > 1e-9).mean(),
            )
        )
    a = pos[:1].sum()
    two = pos[:2].sum()
    bag["summary"].append(
        dict(
            **key,
            n=len(days),
            trials=len(draws),
            delta=delta[0],
            dd=delta[1],
            win=delta[2],
            without=passive.gain,
            with_policy=full.gain,
            positive=len(pos),
            negative=len(negative),
            pos_sum=pos.sum(),
            neg_sum=negative.sum(),
            largest=a,
            top2=two,
            top3=pos[:3].sum(),
            share1=a / delta[0] if delta[0] > 0 else np.nan,
            share2=two / delta[0] if delta[0] > 0 else np.nan,
            share_positive=two / pos.sum() if len(pos) else 0.0,
            standard_error_max=sem[:, 0].max(),
        )
    )
    # 针对最大的几次边际贡献，同时关掉该规则，但允许当天照常买入和其他规则运作。
    order = np.argsort(-first, kind="stable")
    p = plan
    for j in range(min(5, len(pos))):
        idx = days[order[j]]
        reset = r.parse(passive_set[off_idx[idx]])
        p = c.override(p, src.days[idx], reset, src.days[idx + 1])
        stat = e.run(src, p, b)[0]
        bag["remove"].append(
            dict(
                **key,
                number=j + 1,
                latest=src.days[idx],
                symbol=src.names[src.t.code[idx]],
                gain=stat.gain,
                dd=stat.dd,
                win=stat.win,
                vs_off=np.log((1 + stat.gain) / (1 + passive.gain)),
            )
        )


def modules(ix=None):
    out = []
    if ix is None:
        ix = storage.get("ablate", "ablate")
    for (tag, start, mode), z in ix.groupby(["tag", "start", "mode"], sort=False):
        z = z.set_index("variant")

        def utility(mask):
            x = z.loc[f"rule{mask:03b}"]
            return np.array([np.log1p(x.gain), x.dd, x.win, x.sharpe])

        observed = []
        for bit, name in [(4, "renew"), (2, "allocate"), (1, "stage")]:
            val = np.zeros(4)
            for k in range(8):
                if k & bit:
                    continue
                n = k.bit_count()
                val += (
                    (utility(k | bit) - utility(k))
                    * factorial(n)
                    * factorial(2 - n)
                    / 6
                )
            observed.append(val)
            out.append(
                dict(
                    tag=tag,
                    start=start,
                    mode=mode,
                    change=name,
                    log_growth=val[0],
                    dd=val[1],
                    win=val[2],
                    sharpe=val[3],
                )
            )
        np.testing.assert_allclose(
            np.sum(observed, axis=0), utility(7) - utility(0), atol=1.0e-10
        )
    return pd.DataFrame(out)


def run(data):
    inputs.check()
    src = c.strict(data)
    bag = c.collection()
    for b in (FIRST, DIRECT):
        ids = np.flatnonzero(
            (src.days >= b) & (src.t.code >= 0) & (src.days < src.days[-1])
        ).astype(np.int32)
        rng = np.random.default_rng(SEED + b)
        right = np.stack([rng.permutation(ids) for _ in range(DRAWS // 2)])
        draws = np.concatenate([right, right[:, ::-1]])
        for name, p in catalog.focus().items():
            changes(src, name, p, b, "renew", ablate.off(p), draws, bag)
            if name in ("M40", "M45", "N45", "P45"):
                for k, method in (("allocate", ablate.even), ("stage", ablate.whole)):
                    changes(src, name, p, b, k, method(p), draws[:], bag)
            print("归因", b, name, flush=True)
    bag["modules"].append(modules())
    return c.join(bag)
