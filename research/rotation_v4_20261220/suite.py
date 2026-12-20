"""按阶段调用。此模块只由离线验证入口加载。"""

from __future__ import annotations

from hashlib import sha256
from importlib import import_module

import numpy as np
import pandas as pd

from . import grid, inputs, ledger


def digest(data):
    rows = []
    arrs = dict(
        **data.t._asdict(),
        names=np.array(data.names, dtype=str),
        factor=data.factors.to_numpy(float),
        macro=data.macro.to_numpy(float),
        cut=data.cut,
    )
    for field, arr in list(arrs.items()) + list(
        zip(data.feed._fields[1:], data.feed[1:])
    ):
        h = np.ascontiguousarray(arr)
        if h.dtype.kind == "f":
            h = h.copy()
            h[np.isnan(h)] = np.nan
        rows.append(
            dict(
                field=field,
                shape=",".join(map(str, h.shape)),
                sha=sha256(h.tobytes()).hexdigest(),
            )
        )
    return pd.DataFrame(rows)


def reference(data, old, raw):
    from . import batch
    from . import rules as r

    q = grid.through(data, 20170101, 20230101)
    plans = {**r.OLD, **r.controls()}
    cases = []
    for m in dict.fromkeys([*grid.MODES, *grid.PAST]):
        z = batch.frame(q, plans, start=20170101, mode=m)
        cases.append(z.reset_index(names="tag").assign(mode=m))
    dates = pd.DataFrame(
        [
            dict(
                name=k,
                count=len(v),
                sha=sha256(np.ascontiguousarray(v, dtype="<i8").tobytes()).hexdigest(),
            )
            for k, v in sorted(raw.items())
            if v is not None
        ]
    )
    return dict(
        witness=ledger.baseline(data),
        signals=data.quality(),
        current=digest(data),
        prior=digest(old),
        coverage=pd.concat(cases, ignore_index=True),
        minutes=dates,
    )


def compute(name, data, env):
    if name == "reference":
        return reference(data, inputs.rebuild(True)[0], env.a.raw)
    if name == "capital":
        from . import capital

        return capital.run(data, inputs.rebuild(True)[0], env.a.raw)
    if name in ("gates", "holding"):
        module = import_module("." + name, __package__)
        return module.run(data, inputs.rebuild(True)[0], env.a.raw)
    if name == "upstream":
        from . import upstream

        return upstream.run(data, env)
    if name in ("history", "further", "timing", "bridge", "allocation"):
        return import_module("." + name, __package__).run(data, inputs.rebuild(True)[0])
    if name in (
        "integrity",
        "evidence",
        "examples",
        "challenge",
        "graded",
        "failures",
        "frontier",
        "auctionproof",
        "stability",
        "minuteprice",
        "boundary",
        "tail",
        "footprint",
        "overlap",
        "cycles",
    ):
        return import_module("." + name, __package__).run(data, env.a.raw)
    if name == "middle":
        return grid.run(data, "middle")
    if name == "wide":
        return grid.run(data)
    if name == "triple":
        from . import stress

        return stress.triple(data)
    return import_module(
        "." + ("wide" if name == "sobol" else "localtest" if name == "local" else name),
        __package__,
    ).run(data)
