"""共同自然月重抽样、逐年与逐季留出和历史波动约束。评估量不参与当期委托。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from research.duo_v4_20261220 import inference as prior
from research.multi_v4_20261220 import metrics, reserve

from . import design as d
from . import family, stress, suite
from . import portfolios as pf
from . import readouts as ro

TAGS = (*ro.ALL, *pf.FOCUS)
BASES = (*family.BASES, "B_KK_atr50_25", "B_GK_atr50_25")
SCENES = ("matched", "direct", "joint", "late", "joint_late", "reserve15")


def paths(env, tags, mode, source=pf, known=None):
    out = {}
    targets = []
    if mode != "reserve15":
        g = (
            known
            if known is not None
            else pd.concat(
                [suite.table("scenes", folder) for folder in ("stress", "pressure")]
            )
        )
        g = g[g["mode"] == mode].drop_duplicates("tag").set_index("tag")
    else:
        g = source.gather("risk", tags)
        g = g[g.risk.eq("15_242") & g.origin.eq(d.b.G)].set_index("tag")
    for tag in tags:
        if mode == "joint_late":
            path = (
                env.pair(tag, mode=mode)[0]
                if tag in env.policy
                else stress.prior_pressure(env, tag)
            )
        elif mode == "reserve15":
            path = env.view(tag).copy()
            overlay = reserve.intervals(path, 0.15, 242)
            np.testing.assert_allclose(
                overlay, reserve.streaming(path, 0.15, 242), atol=1.0e-9
            )
            path["nav"] = overlay[:, 0]
        else:
            path = env.view(tag, mode=mode)
        keys = ("gain", "dd", "vol", "sharpe")
        if mode == "reserve15":
            value = reserve.metrics(path.nav.to_numpy())
            keys = tuple(k for k in keys if k in g.columns and k in value)
            assert "gain" in keys and "dd" in keys
        else:
            value = metrics.measure(path)
        np.testing.assert_allclose(
            [value[k] for k in keys],
            g.loc[tag, list(keys)].to_numpy(float),
            atol=1.0e-9,
        )
        out[tag] = path
        for year in metrics.years(path) if mode != "reserve15" else []:
            targets.append(dict(tag=tag, mode=mode, **year))
    return out, targets


def sample(paths, mode, groups):
    names = list(paths)
    moments = np.stack([prior.budget(paths[tag]) for tag in names])
    size = moments.shape[1]
    assert size == 45
    base = prior.draw(moments, np.arange(size)[None, :])[:, 0]
    keys = list(prior.COLUMNS)
    for j, tag in enumerate(names):
        frame = paths[tag]
        # 预留资金不改变任何一次已开仓的胜负，其他活动列仍在原账。
        values = metrics.measure(frame)
        np.testing.assert_allclose(base[j], [values[k] for k in keys], atol=1.0e-9)
        if mode == "reserve15":
            for row in metrics.years(frame):
                groups["scaled"].append(
                    dict(
                        tag=tag,
                        **{
                            k: row[k]
                            for k in (
                                "year",
                                "w",
                                "n",
                                "win",
                                "gain",
                                "cumulative",
                                "dd",
                                "sharpe",
                                "vol",
                            )
                        },
                    )
                )
    for block in (1, 3, 6):
        idx = prior.index(size, block)
        bundle = prior.draw(moments, idx)
        for j, tag in enumerate(names):
            v = bundle[j]
            groups["interval"].append(
                dict(
                    tag=tag, mode=mode, block=block, draws=len(idx), **prior.metrics(v)
                )
            )
            for other in BASES:
                if tag == other:
                    continue
                delta = v - bundle[names.index(other)]
                record = dict(
                    tag=tag, base=other, mode=mode, block=block, draws=len(idx)
                )
                for k, measure in enumerate(keys):
                    better = delta[:, k] * (-1 if measure in ("dd", "vol") else 1)
                    record[measure + "_up"] = np.mean(better > 1.0e-10)
                    record[measure + "_tie"] = np.mean(np.abs(better) <= 1.0e-10)
                record["sharpe_draw"] = np.mean(
                    (delta[:, 1] < -1.0e-10) & (delta[:, 3] > 1.0e-10)
                )
                record["all_three"] = np.mean(
                    (delta[:, 0] > 1.0e-10)
                    & (delta[:, 1] < -1.0e-10)
                    & (delta[:, 2] > 1.0e-10)
                )
                groups["relative"].append(dict(**record, **prior.metrics(delta)))
    months = np.unique(next(iter(paths.values())).index.to_numpy() // 100)
    year = months // 100
    quarter = year * 4 + ((months % 100) - 1) // 3
    for kind, group in (("month", months), ("quarter", quarter), ("year", year)):
        for v in np.unique(group):
            keep = group != v
            # 这是对原路径的同步缺段诊断。留出区间内交易不会变成重新可下的单。
            data = prior.draw(moments, np.flatnonzero(keep)[None, :])[:, 0]
            for j, tag in enumerate(names):
                row = dict(
                    tag=tag,
                    mode=mode,
                    kind=kind,
                    first=months[~keep][0],
                    last=months[~keep][-1],
                )
                groups["omit"].append(
                    dict(**row, **dict(zip(keys, data[j], strict=True)))
                )


def run(env):
    d.verify("INFERENCE_PLAN.md", family.PIN)
    pf.attach(env)
    groups = defaultdict(list)
    for mode in SCENES:
        g, annual = paths(env, TAGS, mode)
        sample(g, mode, groups)
        groups["annual"].extend(annual)
        print("配对重采样", mode, len(g), flush=True)
    out = {k: pd.DataFrame(v) for k, v in groups.items()}
    out["core"] = out["relative"].query(
        "mode=='matched' and block==3 and base=='Four_H_Kpair'"
    )
    return out, {"annual", "relative", "omit", "interval", "scaled"}
