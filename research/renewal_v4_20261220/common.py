"""同一份行情和压力输入分派给已经锁定的两代账户。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import pandas as pd

from research.rotation_v4_20261220 import (
    batch,
    credible,
)
from research.rotation_v4_20261220 import (
    engine as previous,
)
from research.rotation_v4_20261220 import (
    ledger as prior,
)
from research.rotation_v4_20261220 import (
    oracle as check,
)

from . import account, decisions, inputs, ledger, oracle, reference
from . import rules as r


def strict(data):
    return decisions.prepare(credible.strict(data))


def raw(data):
    return decisions.prepare(data)


def none(data):
    bars = data.t.bars.copy()
    bars[:, :, 12] = 0
    return replace(data, feed=data.feed._replace(t=data.t._replace(bars=bars)))


def base(data):
    return {k: p for k, p in reference.models(data).items() if k in inputs.OLD}


def model(tag):
    return previous if tag in inputs.OLD else account


def simulate(data, tag, p, start=inputs.FIRST, mode="matched", shock=None, end=None):
    return model(tag).run(data, p, start, mode, shock, end)


def stats(data, tag, p, *args, **kwargs):
    return simulate(data, tag, p, *args, **kwargs)[0]


def details(data, tag, p, raw, *args, **kwargs):
    return (prior if tag in inputs.OLD else ledger).details(
        data, p, raw, *args, **kwargs
    )


def verify(data, tag, p, raw, *args, **kwargs):
    return (check if tag in inputs.OLD else oracle).verify(
        data, p, raw, *args, **kwargs
    )


def shocks(
    data,
    tag,
    p,
    actions,
    mode="matched",
    start=inputs.FIRST,
    base=None,
    end=None,
    save=False,
):
    fn = batch.shocks if tag in inputs.OLD else account.shocks
    return fn(data, p, actions, mode, start, base, end, save)


def join(d):
    return {
        k: pd.concat(v, ignore_index=True)
        if isinstance(v[0], pd.DataFrame)
        else pd.DataFrame(v)
        for k, v in d.items()
        if len(v)
    }


def derive(g):
    return prior.record(g)


def override(p, day, at, next_day=None):
    """只更动指定信号的规则，原来其他日和此前开仓均不改变。"""
    schedule = dict(r.schedule(p))
    saved = max(k for k in schedule if k <= day)
    if next_day:
        schedule.setdefault(int(next_day), schedule[saved])
    schedule[int(day)] = at
    return schedule


def reprice(p, func):
    if isinstance(p, dict):
        return {k: func(x) for k, x in p.items()}
    return func(p)


def collection():
    return defaultdict(list)
