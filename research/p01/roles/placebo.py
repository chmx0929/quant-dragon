"""同波内随机互换角色、固定关联后随机互换角色、同日候选打乱排序。逐次重跑账户。"""

from __future__ import annotations

import argparse
from math import sqrt
import numpy as np
import pandas as pd
from numba import njit

from research.concept_roles.rotation.common import (
    COST,
    END,
    POOLS,
    PERIODS,
    panel,
    window,
)
from .capture import DEST
from . import group, portfolio, policy, study

N = 400
SEED = 38631
SPECS = [(0, 0, k) for k in (0, 1, 2, 3, 6, 7, 8, 10, 13, 16, 17, 18, 19, 36, 44)] + [
    (1, 0, 0),
    (2, 0, 0),
    (8, 0, 0),
    (9, 0, 0),
    (13, 0, 0),
    (0, 7, 0),
    (9, 8, 0),
    (9, 8, 19),
    (9, 8, 39),
    (13, 8, 23),
    (9, 6, 0),
    (9, 6, 19),
    (9, 6, 44),
    (9, 8, 44),
    (9, 0, 19),
    (0, 8, 19),
    (0, 25, 19),
    (0, 25, 8),
    (0, 25, 44),
    (0, 6, 19),
    (1, 25, 19),
    (3, 25, 19),
    (2, 25, 19),
    (12, 25, 19),
    (12, 25, 24),
]
PHASES = ("full", "train", "screen", "review")


@njit(cache=True)
def permute(reg_mask, cols, seed):
    """只交换当时同一波内的角色，股价、人数和兼任分布保持不变。"""
    np.random.seed(seed)
    out = reg_mask.copy()
    for i in range(len(cols)):
        for a in range(1, cols.shape[1]):
            if cols[i, a] < 0:
                break
            b = np.random.randint(0, a + 1)
            out[i, a], out[i, b] = out[i, b], out[i, a]
    return out


@njit(cache=True)
def mix_scores(ids, pct, flow, seed):
    """在同一信号日只打乱同群当日均值。保留人数门槛，不将未来数据移到过去。"""
    np.random.seed(seed)
    new = flow.copy()
    for col in (10, 11):
        start = 0
        allowed = np.empty(len(ids), np.int32)
        n = 0
        for i in range(len(ids)):
            if ids[i, 0] != ids[start, 0]:
                start = i
                n = 0
            if pct[i] <= 6 or flow[i, 0, col - 6] < (4 if col == 10 else 2):
                continue
            allowed[n] = i
            n += 1
            j = allowed[np.random.randint(0, n)]
            new[i, 0, col], new[j, 0, col] = new[j, 0, col], new[i, 0, col]
    return new


def inputs(x, assets, state, test, seed):
    p = x.p
    if test == "score":
        flags, rel = x.obs.flags, x.obs.rel
        flow = mix_scores(x.ids, x.pct, x.obs.flow, seed)
    else:
        r = x.reg
        fake = permute(r.mask, r.cols, seed)
        if test == "mask":
            rel = group.relations(r.cols, fake, r.times, r.invalid, x.ids, 1, 120)
        elif test == "fixed":
            rel = x.obs.rel
        else:
            raise ValueError("未知对照")
        flags, flow = group.behavior(
            x.ids, rel, r.cols, fake, r.times, r.invalid, state, p.ret, 2, 0.01
        )
    sig = policy.plans(
        x.pairs, x.ids, x.pct, rel, flags, flow, assets.risks, len(p.days)
    )
    if test == "score":
        return (*x.items[:3], sig, *x.items[4:])
    confirm = policy.decisions(
        x.ids, flags, p.mark, p.aopen, p.adj, p.valid, policy.DELAY
    )
    cue, cause = policy.sell_dates(
        x.ids,
        flags,
        assets.masks,
        assets.suppress,
        False,
        assets.q[:, :, 4],
        p.aopen,
        p.adj,
        p.close < p.open,
    )
    return (*x.items[:3], sig, confirm, cue, cause, policy.DELAY)


def trials(p, assets, x, source, n, extra=()):
    all_specs = list(dict.fromkeys(SPECS + list(extra)))
    tests = portfolio.tests_for(x, all_specs)
    state = group.prices(p)
    stages = [window(p, *PERIODS[k]) for k in PHASES]
    base = pd.DataFrame(all_specs, columns=study.SPECS)
    slabs = []
    for test in ("plain", "score", "mask", "fixed"):
        result = []
        for seed in range(n if test != "plain" else 1):
            data = (
                x.items
                if test == "plain"
                else inputs(x, assets, state, test, SEED + seed)
            )
            arr = [
                portfolio.batch(data, tests, a, b, sqrt(1 - COST))[:, :5]
                for a, b in stages
            ]
            result.append(np.column_stack(arr))
        df = pd.DataFrame(
            np.vstack(result),
            columns=[k + "_" + v for k in PHASES for v in portfolio.FIELDS[:5]],
        )
        index = pd.concat([base] * len(result), ignore_index=True)
        index["draw"] = np.repeat(np.arange(len(result)), len(base))
        slabs.append(pd.concat([index, df], axis=1).assign(test=test, source=source))
        print(source, test, len(result), flush=True)
    return pd.concat(slabs, ignore_index=True)


def summarize(data):
    rows = []
    for key, z in data.groupby(["source", *study.SPECS]):
        orig = z[z.test == "plain"].iloc[0]
        for name, d in z[z.test != "plain"].groupby("test"):
            for phase in ("full", "review"):
                col = phase + "_total"
                values = d[col].to_numpy()
                q = orig[col]
                dd = orig[phase + "_dd"]
                win = orig[phase + "_wins"] / max(orig[phase + "_closed"], 1)
                rows.append(
                    dict(
                        source=key[0],
                        pool=key[1],
                        buy=key[2],
                        sell=key[3],
                        test=name,
                        slice=phase,
                        total=q,
                        dd=dd,
                        win=win,
                        draws=len(d),
                        median=np.median(values),
                        p05=np.quantile(values, 0.05),
                        p95=np.quantile(values, 0.95),
                        equal_or_better=np.mean(values >= q - 1e-10),
                        better_dd=np.mean(d[phase + "_dd"] <= dd + 1e-10),
                        better_win=np.mean(
                            d[phase + "_wins"] / d[phase + "_closed"].clip(lower=1)
                            >= win - 1e-10
                        ),
                    )
                )
    return pd.DataFrame(rows)


def main(n):
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    rows = []
    for source in POOLS:
        reg = group.registry(p, source)
        for mode in ("standard", "no_concept"):
            x = portfolio.setup(p, assets, reg, mode)
            rows.append(trials(p, assets, x, source, n).assign(mode=mode))
    d = pd.concat(rows, ignore_index=True)
    d.to_parquet(DEST / "placebo.parquet", index=False)
    pd.concat([summarize(f).assign(mode=m) for m, f in d.groupby("mode")]).to_csv(
        DEST / "placebo.csv", index=False, encoding="utf-8-sig"
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--n", type=int, default=N)
    main(cli.parse_args().n)
