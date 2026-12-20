"""对资金分配追加组用相同的故障、重抽样和执行口径做反证，切换时不重置历史。"""

from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd

from . import (
    challenge,
    diagnosis,
    funds,
    impact,
    inference,
    limits,
    partial,
    route,
    stress,
)
from . import design as d
from . import (
    extended as ext,
)
from . import (
    shocks as sh,
)


def neighbors(env, bank):
    result = []
    for tag, p in bank.items():
        dated = isinstance(p, dict)
        choices = p if dated else {0: p}
        paths = {}
        for k, q in choices.items():
            opts = dict(limits.neighbors(q))
            if q.shift:
                for sign in (-1, 1):
                    opts["span" + str(sign)] = replace(q, span=max(1, q.span + sign))
            paths[k] = opts
        labels = sorted(set.intersection(*(set(v) for v in paths.values())))
        tried = set()
        for label in ["center", *(k for k in labels if k != "center")]:
            rules = {k: m[label] for k, m in paths.items()}
            key = tuple(rules.items())
            if key in tried:
                continue
            tried.add(key)
            for mode in funds.MARKETS:
                g, m, _, _ = env.pair(
                    rules if dated else rules[0], mode=mode, verify=False
                )
                result.append(dict(tag=tag, mode=mode, test=label, **m))
    data = pd.DataFrame(result)
    a = data[(data.test == "center") & (data["mode"] == "matched")].set_index("tag")
    np.testing.assert_allclose(a.gain, ext.overview().loc[a.index, "gain"], atol=1e-9)
    return data


def run(env):
    bank, _ = funds.attach(env)
    ref = (*inference.BASES, funds.ROOT)
    targets = (*ref, *bank)
    data, packed = stress.test(env, targets, ext)
    data["random_pairs"] = data.pop("relative")
    hist = defaultdict(list)
    for mode in inference.SCENES:
        paths, annual = inference.paths(env, targets, mode, ext, data["scenes"])
        inference.sample(paths, mode, hist)
        hist["annual"].extend(annual)
    data.update({k: pd.DataFrame(r) for k, r in hist.items()})
    jobs = sh.Tests(env, tuple(bank))
    existing = ext.split("deals", (*d.OLD, *bank, funds.ROOT))
    data["drop"] = impact.focus(jobs, existing)
    data["common"] = challenge.shared(
        sh.Tests(env, (*d.OLD, *bank, funds.ROOT)), existing
    )
    data.update(impact.timing(jobs))
    data.update(impact.blocks(jobs, ext))
    data.update(diagnosis.distribution(env, bank, ext))
    data["paired"] = diagnosis.pairs(env, jobs)
    rows = []
    for tag, p in bank.items():
        control = {mode: env.pair(tag, mode=mode) for mode in ("matched", "joint")}
        for mode, trial, part in partial.TRIALS:
            a = partial.one(env, p, mode, trial, part, control[mode])[0]
            rows.append(dict(tag=tag, **a))
    data["fractional"] = pd.DataFrame(rows)
    data["correction"] = challenge.selection(ext, (*route.TAG, *bank))
    data["neighbors"] = neighbors(env, bank)
    return data, {
        *packed,
        "random_pairs",
        "annual",
        "common",
        "interval",
        "omit",
        "drop",
        "age_hist",
        "each",
        "neighbors",
        "single_shift",
    }
