"""不以直接竞价期表现挑选起点。训练时物理截断，所有候选完全相同。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.rotation_v4_20261220 import credible

from . import account as a
from . import decisions, inputs, score, storage
from . import rules as r

AXES = dict(
    bid=((50, 20, 60, 10), (50, 20, 50, 10), (40, 10, 70, 30), (70, 30, 40, 10)),
    base=((3, 3, 6, 4), (4, 3, 7, 4), (5, 4, 8, 4)),
    holder=(7, 9, 12),
    market=(1, 5, 7),
    gates=((0, -20), (15, -10), (25, 0)),
    rule=((1, 1), (1, 4), (1, 6), (2, 4), (3, 4), (6, 6), (7, 6), (8, 4)),
    first=(1, 2, 3),
    money=((10, 20), (10, 35), (10, 45), (21, 20), (21, 35), (21, 45)),
)
TRAIN = (
    (20170101, 20230101, inputs.FIRST),
    (inputs.FIRST, inputs.DIRECT, inputs.DIRECT),
    (inputs.FIRST, 20260101, 20260101),
)
PICKS = ("mean", "raw", "pressure")


def library():
    dims = tuple(map(len, AXES.values()))
    index = np.indices(dims, dtype=np.int8).reshape(len(dims), -1).T
    X = np.tile(r.vector(r.C35), (len(index), 1))
    S = len(r.FAST)
    for (k, v), lev, cols in zip(
        AXES.items(),
        index.T,
        [
            [1, 2, S + 1, S + 2],
            [3, 4, S + 3, S + 4],
            [9],
            [10],
            [11, 12],
            [8, 13],
            [S + 23],
            [2 * S, 2 * S + 1],
        ],
        strict=True,
    ):
        X[:, cols] = np.asarray(v)[lev].reshape(len(index), len(cols))
    return X, index, dims


def train(raw, begin, end, effective):
    data = decisions.prepare(raw.trim(end))
    n = data.lo(begin)
    mid = data.days[(n + len(data.days)) // 2]
    assert data.days[-1] < effective and 0 <= n < len(data.days) - 1
    X, iz, dims = library()
    parts = {}
    fields = []
    for label, b, stop, mode, w in (
        ("raw", begin, None, "matched", 0.50),
        ("late", begin, None, "late", 0.20),
        ("five", begin, None, "five", 0.15),
        ("older", begin, mid, "matched", 0.075),
        ("newer", mid, None, "matched", 0.075),
    ):
        z = a.many(data, X, b, mode, end=stop)
        value = score.value(z, (data.lo(stop) if stop else len(data.days)) - data.lo(b))
        parts[label] = value
        fields.append(value * w)
        if label == "raw":
            main = z
    parts["pressure"] = total = np.sum(fields, axis=0)
    pick = []
    levels = []
    for (key, vals), ix in zip(AXES.items(), iz.T, strict=True):
        profile = [total[ix == k].mean() for k in range(len(vals))]
        pick.append(np.argmax(profile))
        for j, name in enumerate(vals):
            levels.append(
                dict(
                    effective=effective,
                    axis=key,
                    level=j,
                    setting=str(name),
                    avg=profile[j],
                    best=j == pick[-1],
                )
            )
    ids = dict(
        mean=np.ravel_multi_index(tuple(pick), dims),
        raw=parts["raw"].argmax(),
        pressure=total.argmax(),
    )
    result = []
    for tag, j in ids.items():
        p = r.parse(X[j])
        row = r.save(tag, p)[0]
        row.update(
            effective=effective,
            begin=data.days[n],
            train_last=data.days[-1],
            samples=len(X),
            pos=j,
            **{k: v[j] for k, v in parts.items()},
            **score.describe(main[j]),
        )
        result.append(row)
    print("仅用至", data.days[-1], len(X), ids, flush=True)
    return result, levels


def choices(result):
    folds = r.load(result)
    out = {}
    for k, p in folds.items():
        out["T_" + k] = {
            0: p[inputs.FIRST],
            inputs.DIRECT: p[inputs.DIRECT],
            20260101: p[20260101],
        }
        out["F_" + k] = p[inputs.FIRST]
        out["R_" + k] = p[inputs.DIRECT]
        out["Y_" + k] = p[20260101]
    return out


def load():
    return choices(storage.get("training", "selected"))


def run(data):
    inputs.check()
    src = credible.strict(data)
    rows = []
    group = []
    for b, e, d in TRAIN:
        x, y = train(src, b, e, d)
        rows.extend(x)
        group.extend(y)
    selected = pd.DataFrame(rows)
    plans = choices(selected)
    summary = []
    for k, p in plans.items():
        for label, b in (
            ("strict", inputs.FIRST),
            ("recent", inputs.DIRECT),
            ("year26", 20260101),
        ):
            if (k.startswith("Y_") and b < 20260101) or (
                k.startswith("R_") and b < inputs.DIRECT
            ):
                continue
            for mode in ("matched", "joint_late"):
                result = a.run(src, p, b, mode)[0]
                summary.append(dict(tag=k, sample=label, mode=mode, **result.to_dict()))
    return dict(
        selected=selected, levels=pd.DataFrame(group), summary=pd.DataFrame(summary)
    )
