"""追加规则按同样的日期截断训练。规则族设计看过全期，不能当作未接触样本的前推表现。"""

from __future__ import annotations

import numpy as np

from . import (
    account as a,
)
from . import (
    catalog,
    inputs,
    ledger,
    performance,
    score,
    training,
)
from . import (
    common as c,
)
from . import (
    rules as r,
)
from . import (
    secondary as q,
)
from .inputs import DIRECT, FIRST


def select(g, values):
    # 同一单项的强弱取其他维度的平均。分支同规则组只统计一次共同规则。
    mask = np.full(len(g), True)
    for name in q.KNOBS:
        keys = g[name].values
        best = max(g[name].unique(), key=lambda x: np.mean(values[keys == x]))
        mask &= keys == best
    assert mask.sum() == 1
    return mask.argmax()


def fit(src, grid, params, begin, end, effective, bag):
    train = src.trim(end)
    assert train.days[-1] < effective
    mid = train.days[(train.lo(begin) + len(train.days)) // 2]
    result = {}
    for key, b, hi, mode in (
        ("raw", begin, None, "matched"),
        ("late", begin, None, "late"),
        ("five", begin, None, "five"),
        ("older", begin, mid, "matched"),
        ("newer", mid, None, "matched"),
    ):
        x = train if not hi else train.trim(hi)
        v = q.batch(x, params, b, mode)
        result[key] = score.value(v, len(x.days) - x.lo(b))
    y = result["pressure"] = (
        0.50 * result["raw"]
        + 0.20 * result["late"]
        + 0.15 * result["five"]
        + 0.075 * result["older"]
        + 0.075 * result["newer"]
    )
    same = grid.leader == grid.brk
    smooth = (grid.power <= 40) & (grid.width >= 20)
    choices = {}
    for group, mask in [
        ("full", np.ones(len(grid), bool)),
        ("soft", smooth),
        ("same", same),
        ("simple", smooth & same),
    ]:
        sub = grid[mask]
        for name, pos in (
            ("raw", result["raw"][mask].argmax()),
            ("pressure", y[mask].argmax()),
            ("mean", select(sub, y[mask])),
        ):
            tag = group + "_" + name
            row = int(sub.index[pos])
            choices[tag] = row
            bag["selections"].append(
                dict(
                    tag=tag,
                    effective=effective,
                    begin=train.days[train.lo(begin)],
                    last=train.days[-1],
                    pool=len(sub),
                    row=row,
                    **grid.loc[row].to_dict(),
                    **{k: v[row] for k, v in result.items()},
                )
            )
    return choices


def apply(src, choices, grid, plans):
    # 只有训练截止后第一天的信号才使用新参数。清单只对该日以后的信号生效。
    out = {}
    for tag in choices[0][1]:
        x = {}
        for i, (stamp, items) in enumerate(choices):
            left, right = q.pair(grid.iloc[items[tag]], plans)
            start = src.lo(stamp)
            end = src.lo(choices[i + 1][0]) if i < len(choices) - 1 else len(src.days)
            x[stamp if i else 0] = last = left
            for j in range(start, end):
                if src.t.code[j] < 0:
                    continue
                next_plan = (left, right)[src.t.leg[j]]
                if last != next_plan:
                    x[int(src.days[j])] = last = next_plan
        out[tag] = x
    return out


def run(data):
    inputs.check()
    src = c.strict(data)
    grid = q.grid()
    plans = catalog.read()
    params = q.books(grid, plans)
    out = c.collection()
    choices = []
    for begin, end, stamp in training.TRAIN:
        choices.append((stamp, fit(src, grid, params, begin, end, stamp, out)))
        print("追加训练", begin, end, flush=True)
    models = apply(src, choices, grid, plans)
    for tag, x in models.items():
        out["policies"].extend(r.save(tag, x))
        for i, (stamp, _) in enumerate(choices):
            if not i:
                continue
            old = apply(src, choices[:i], grid, plans)[tag]
            j = src.lo(stamp) + 1
            d = src.days[j]
            _, g0, h0, l0 = a.run(src, x, FIRST, end=d)
            _, g1, h1, l1 = a.run(src, old, FIRST, end=d)
            np.testing.assert_array_equal(g0.nav, g1.nav)
            np.testing.assert_array_equal(h0[:-1], h1[:-1])
            np.testing.assert_array_equal(l0, l1)
        for b in (FIRST, DIRECT):
            for mode in ("matched", "joint_late", "hard"):
                for label, qry in [
                    ("rolling", x),
                    (
                        "fixed",
                        apply(src, choices[: (1 if b == FIRST else 2)], grid, plans)[
                            tag
                        ],
                    ),
                ]:
                    stat, y, _, _ = a.run(src, qry, b, mode)
                    g = c.derive(y)
                    fields = dict(start=b, mode=mode, selection=label)
                    out["summary"].append(performance.note(stat, g, tag=tag, **fields))
                    out["annual"].extend(ledger.annual(tag, g, **fields))
    d = c.join(out)
    assert r.load(d["policies"]) == models
    return d
