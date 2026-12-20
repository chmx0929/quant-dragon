"""最后的离散全交叉。本模块只产生研究用选择和摘要，不改旧研究。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from time import monotonic

import numpy as np
import pandas as pd

from .. import account, catalog, inputs, pair, rules, score, secondary, sensitivity
from .. import common as c
from ..independent_exit.grid import fixed
from ..inputs import DIRECT, FIRST

ROOT = Path(__file__).resolve().parent
DIGEST = "71b5c752641d259a48458316ec5d528b463acfec989b54669b3e220438962b53"
FAST = (
    ("G45", "H45"),
    ("M40", "M40"),
    ("P45", "P45"),
    ("G45", "G45"),
    ("H45", "H45"),
    ("G3", "H3"),
    ("V", "V"),
    ("U", "U"),
)
BID = (
    (60, 40, 60, 50),
    (50, 20, 50, 10),
    (55, 30, 55, 30),
    (70, 45, 70, 45),
    (50, 0, 50, 0),
)
ASK = ((40, 25, 2), (25, 25, 1), (60, 40, 2), (0, 0, 0))
EARLY = ((3, 3), (4, 3), (4, 4), (5, 3))
LATE = ((6, 4), (7, 4), (8, 4))
# 方法，首份日期，次份日期。0 表示正好到期。负数表示相对到期提前多少天。
SPLIT = ((1, 4, 5), (4, -1, -1), (4, 0, 5), (2, -1, -1), (6, -2, -1), (5, -1, -1))
SHARE = (50, 67, 80)
# 活跃度窗口，倾斜，半宽，市场列，方法。只有第 0 档用硬界。
FUND = (
    (20, 45, 0, 1, 0),
    (20, 40, 20, 1, 0),
    (20, 35, 20, 1, 0),
    (20, 30, 40, 1, 0),
    (21, 40, 20, 1, 0),
    (22, 40, 20, 1, 0),
    (20, 40, 20, 1, 1),
    (20, 40, 20, 9, 0),
    (20, 40, 20, 10, 0),
    (21, 40, 40, 9, 0),
    (22, 35, 20, 10, 0),
    (20, 40, 20, 9, 1),
)
MULT = (100, 85)
AXES = dict(
    fast=FAST,
    bid=BID,
    ask=ASK,
    early=EARLY,
    late=LATE,
    split=SPLIT,
    share=SHARE,
    fund=FUND,
    mult=MULT,
)
SHAPE = tuple(map(len, AXES.values()))
SIZE = int(np.prod(SHAPE))
assert SIZE == 829440
LABELS = ("F", "FS", "FI", "FC", "FIC", "F85")
STOPS = [FIRST, DIRECT, 20260101]
SEGMENTS = (
    ("hist", 20170103, FIRST),
    ("pre", FIRST, DIRECT),
    ("y25", DIRECT, 20260101),
    ("auc", DIRECT, None),
    ("reg", FIRST, None),
)


def check():
    inputs.check()
    assert (
        sha256((ROOT / "PROTOCOL.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        == DIGEST
    )


def factors(src):
    """9 和 10 在本轮明确改为 M1 的当晚及前 2/4 晚均值。既有研究不在该副本运行。"""
    m = src.feed.m.copy()
    assert m.shape[1] == 11
    for j, n in ((9, 3), (10, 5)):
        total = m[:, 1].copy()
        for d in range(1, n):
            total[d:] += m[:-d, 1]
        m[:, j] = total / np.minimum(n, np.arange(1, len(m) + 1))
        np.testing.assert_allclose(
            m[:, j],
            pd.Series(m[:, 1]).rolling(n, min_periods=1).mean(),
            atol=1e-14,
            rtol=0,
        )
    return replace(src, feed=src.feed._replace(m=np.ascontiguousarray(m)))


def prototypes():
    p = catalog.read()
    for letter in ("G", "H"):
        p[letter + "3"] = p[letter + "45"].change(left=dict(extra=3))
    for k, style, h, m, cap in (("V", 1, 0, 0, 3), ("U", 2, 20, -10, 4)):
        p[k] = p["G45"].change(
            left=dict(
                style=style, hold=2, market=7, h=h, m=m, extra=cap, step=20, protect=0
            )
        )
    return p


def matrix():
    """数值行与标签一一对应。候选首名只决定在两行里取哪行，均无主动换股。"""
    g = np.indices(SHAPE, dtype=np.int32).reshape(len(SHAPE), -1)
    codes = dict(zip(AXES, g, strict=True))

    def values(k):
        return np.asarray(AXES[k], dtype=np.int32)[codes[k]].T

    p = prototypes()
    params = np.array([[rules.vector(p[u]), rules.vector(p[v])] for u, v in FAST])[
        codes["fast"]
    ]
    left, right, w = params[:, :, :29], params[:, :, 29:58], params[:, :, 58:]

    def fill(x, cols, vals):
        for j, a in zip(cols, vals, strict=True):
            x[:, :, j] = a[:, None] if isinstance(a, np.ndarray) else a

    a, b, d, e = values("bid")
    fill(left, [1, 2], [a, b])
    fill(right, [1, 2], [d, e])
    fill(left, [3, 4], values("early"))
    first, last, wait = values("ask")
    fill(left, [6, 7], [first, wait])
    fill(right, [6, 7], [last, wait])
    life, life_b = values("late")
    fill(right, [3, 4], [life, life_b])
    method, u, v = values("split")
    # 方法 5 以 M7 判断是否弱市，其他方法保持对照原值。
    fill(
        right,
        [10, 19, 20, 21, 22, 23],
        [
            np.where(method == 5, 7, 5),
            values("share"),
            np.where(u > 0, u, life + u),
            np.where(v > 0, v, life + v),
            3,
            method,
        ],
    )
    for side in (left, right):
        fill(side, [25], [values("mult")])
    span, power, width, market, method = values("fund")
    fill(w, list(range(7)), [span, power, width, market, method, 50, 0])
    assert (params[:, 0, 29:] == params[:, 1, 29:]).all()
    assert not right[:, :, 8].any() and not left[:, :, 19].any()
    assert np.all(right[:, :, 21] > 3) and np.all(right[:, :, 20] <= right[:, :, 3])
    assert set(np.unique(params[:, :, [25, 54]])) == set(MULT)
    res = (
        np.ascontiguousarray(params[:, :, :58].reshape(SIZE, 2, 2, 29)),
        np.ascontiguousarray(w),
    )
    # 两个历史候选嵌入网格。整条参数向量一致，便于交叉验证。
    for f, k in enumerate(("GH45", "GH40")):
        j = np.ravel_multi_index((0, 0, 0, 1, 1, 0, 2, f, 0), SHAPE)
        assert fixed(res, j) == pair.components()[k]
    return res, pd.DataFrame(codes)


def segments(src):
    for k, b, st in SEGMENTS:
        cur = src.trim(st) if st else src
        assert (not st or cur.days[-1] < st) and len(cur.days) == len(cur.t.bars)
        yield k, b, factors(cur)


def scenarios(src, light):
    yield "matched", src, "matched", None
    if light:
        return
    yield "late", src, "late", None
    yield "five", src, "five", None
    for sign, label in ((-1, "down"), (1, "up")):
        yield label, factors(sensitivity.alter(src, 3 * sign)), "matched", None
    for sign, label in ((-1, "short"), (1, "long")):
        ev = account.faults(src.t)
        ev[:, 2] = sign
        yield label, src, "matched", ev


def grade(a, n):
    return (
        score.value(a, n)
        - 0.20 * np.clip(a[:, 9], 0, 1)
        - 0.10 * np.clip(a[:, 8], 0, 1)
    )


def evaluate(src, params, b, out, label):
    n = len(src.days) - src.lo(b)
    print("评分", label, int(src.days[src.lo(b)]), int(src.days[-1]), n, flush=True)
    cols = {}
    metrics = {}
    for name, s, m, ev in scenarios(src, label == "reg"):
        start = monotonic()
        a = secondary.batch(s, params, b, m, ev)
        digest = sha256(np.rint(a * 1.0e8).astype("<i8").tobytes()).hexdigest()
        out["digests"].append(
            dict(
                stage=label,
                mode=name,
                begin=int(src.days[src.lo(b)]),
                end=int(src.days[-1]),
                days=n,
                positions=len(a),
                digest=digest,
            )
        )
        if name == "matched":
            for field in (
                "gain",
                "win",
                "dd",
                "sharpe",
                "n",
                "gross",
                "top1",
                "top3",
                "extended",
                "split_sales",
            ):
                cols[field] = a[:, account.NAMES.index(field)].copy()
        else:
            cols[name + "_gain"] = a[:, 0].copy()
        metrics[name] = grade(a, n)
        del a
        print(name, digest[:9], round(monotonic() - start, 1), flush=True)
    if label != "reg":
        z = metrics
        cols["raw"] = (
            0.35 * z["matched"]
            + 0.15 * z["late"]
            + 0.10 * z["five"]
            + 0.20 * np.minimum(z["down"], z["up"])
            + 0.20 * np.minimum(z["short"], z["long"])
        )
    return pd.DataFrame(cols)


def stable(x):
    y = x.reshape(SHAPE)
    axes = np.array(
        [
            np.broadcast_to(y.mean(axis=k, keepdims=True), SHAPE).ravel()
            for k in range(y.ndim)
        ]
    )
    ans = 0.25 * x + 0.45 * axes.mean(axis=0) + 0.30 * axes.min(axis=0)
    for j in (0, 45091, 111234, SIZE - 1):
        idx = list(np.unravel_index(j, SHAPE))
        means = np.array(
            [
                y[tuple(idx[:k] + [slice(None)] + idx[k + 1 :])].mean()
                for k in range(len(SHAPE))
            ]
        )
        assert (
            abs(ans[j] - 0.25 * x[j] - 0.45 * means.mean() - 0.30 * means.min()) < 1e-10
        )
    return ans


def eligible(g):
    fund = np.asarray(FUND)[g.fund.to_numpy()]
    smooth = (fund[:, 1] <= 40) & (fund[:, 2] >= 20)
    single = np.array([u == v for u, v in FAST])[g.fast.to_numpy()]
    independent = (g.split != 0).to_numpy()
    return dict(
        F=np.ones(SIZE, bool),
        FS=smooth,
        FI=smooth & independent,
        FC=smooth & single,
        FIC=smooth & independent & single,
        F85=smooth & (g.mult == 1).to_numpy(),
    )


def select(params, g, parts):
    """先取历史段，之后的成绩只在其可知时点参与。不同起点重选均不读当年未来收益。"""
    out = c.collection()
    all_rows = eligible(g)
    chosen = {}

    def choose(key, sc, names, at=0):
        for tag in names:
            ok = all_rows.get(tag, all_rows["F"])
            j = int(np.argmax(np.where(ok, np.round(sc, 10), -np.inf)))
            chosen[tag] = j
            out["selection"].append(
                dict(
                    tag=tag,
                    objective=key,
                    at=at,
                    row=j,
                    points=sc[j],
                    n_grid=int(ok.sum()),
                    **g.iloc[j].to_dict(),
                )
            )
            for leg, plan in enumerate(fixed(params, j)):
                out["config"].append(dict(leg=leg, **rules.save(tag, plan)[0]))

    hist = parts["hist"].raw.to_numpy()
    choose("history", stable(hist), ["FB", "R1"], FIRST)
    pre = parts["pre"].raw.to_numpy()
    choose("early", stable((hist + 2 * pre) / 3), ["R2"], DIRECT)
    yr = parts["y25"].raw.to_numpy()
    choose("to25", stable((hist + 2 * pre + 3 * yr) / 6), ["R3"], 20260101)
    recent = parts["auc"].raw.to_numpy()
    choose("recent", stable(recent), ["FA"])
    weights = 0.15 * hist + 0.25 * pre + 0.60 * recent
    ranking = stable(weights)
    choose("total", ranking, LABELS)
    for k, tag in (("auc", "MaxA"), ("reg", "MaxR")):
        choose(k + "_return", parts[k].gain.to_numpy(), [tag])
    return out, chosen, weights, ranking


def schedules(src, config):
    plans = {}
    for tag, g in config.groupby("tag", sort=False):
        assert list(g.leg) == [0, 1]
        plans[tag] = tuple(rules.parse(v) for v in g[rules.COLUMNS].to_numpy())
    result = {
        k: pair.combine(src, *v)
        for k, v in plans.items()
        if k not in ("R1", "R2", "R3")
    }
    seq = [plans[k] for k in ("R1", "R2", "R3")]
    assert seq[0] == plans["FB"]
    roll = {0: seq[0][0]}
    last = roll[0]
    for i in np.flatnonzero(src.t.code >= 0):
        pos = max(0, np.searchsorted(STOPS, src.days[i], side="right") - 1)
        now = seq[pos][src.t.leg[i]]
        if now != last:
            last = roll[int(src.days[i])] = now
    result["FR"] = roll
    return result


def neighbors(j):
    index = list(np.unravel_index(j, SHAPE))
    for axis, k in enumerate(AXES):
        for val in range(SHAPE[axis]):
            if val != index[axis]:
                row = np.ravel_multi_index(
                    index[:axis] + [val] + index[axis + 1 :], SHAPE
                )
                yield k, val, int(row)


def summarize(src, params, g, parts, history):
    from .. import tables

    out, chosen, x, y = select(params, g, parts)
    out["digests"].append(pd.DataFrame(history))
    # 训练选完后再与未来合并制表，不把后验列带入评分。
    chosen_rows = sorted(set(chosen.values()))
    out["profile"].extend(
        parts[k].loc[chosen_rows].rename_axis("row").reset_index().assign(stage=k)
        for k in parts
    )
    full = pd.concat(
        [g, parts["reg"].add_prefix("r_"), parts["auc"].add_prefix("a_")], axis=1
    )
    full["raw"] = x
    full["stable"] = y
    top = full.sort_values("stable", ascending=False, kind="stable").iloc[:50]
    out["top"].append(top.rename_axis("row").reset_index())
    nearby = []
    for j in chosen_rows:
        for axis, val, q in neighbors(j):
            nearby.append(
                dict(parent=j, axis=axis, level=val, row=q, **full.loc[q].to_dict())
            )
    out["neighbors"].append(pd.DataFrame(nearby))
    # 明细账户和矩阵分支匹配。覆盖每个入选行、全部邻域、规律抽样及全部分段的尾仓。
    for k, b, s in segments(src):
        rows = set(chosen_rows) | set(range(0, SIZE, 13007))
        if k in ("auc", "reg"):
            rows.update(row["row"] for row in nearby)
        for j in sorted(rows):
            model = pair.combine(s, *fixed(params, j))
            stat, _, _, lots = account.run(s, model, b)
            # 原明细接口只含公用统计项。从逐日到账金额和余仓市值重新判断是否分批。
            stat["split_sales"] = np.count_nonzero(
                (lots[:, :, 2] > 0) & (lots[:, :, 3] > 0)
            )
            for field in (
                "gain",
                "dd",
                "win",
                "n",
                "sharpe",
                "top1",
                "top3",
                "extended",
                "split_sales",
            ):
                assert abs(stat[field] - parts[k].iloc[j][field]) < 1e-8, (
                    k,
                    b,
                    j,
                    field,
                )
        out["matched_checks"].append(dict(stage=k, positions=len(rows)))
    refs = tables.data("performance", "summary")
    columns = []
    for key in ("v4", "L45_U", "GH45", "GH40"):
        more = np.ones(SIZE, bool)
        risk = more.copy()
        for prefix, sample in (("a_", "recent"), ("r_", "strict")):
            ref = refs[(refs.tag == key) & (refs["sample"] == sample)].iloc[0]
            more &= full[prefix + "gain"].to_numpy() > ref.gain + 1e-9
            risk &= (
                (full[prefix + "sharpe"].to_numpy() > ref.sharpe + 1e-9)
                & (full[prefix + "dd"].to_numpy() <= ref.dd + 1e-9)
                & (full[prefix + "win"].to_numpy() >= ref.win - 1e-9)
            )
        full[key + "_gain"] = more
        full[key + "_risk"] = more & risk
        columns.extend([key + "_gain", key + "_risk"])
    for k, opts in [("any", [-1])] + [(k, range(len(a))) for k, a in AXES.items()]:
        for j in opts:
            sub = full if k == "any" else full.loc[full[k] == j]
            row = dict(
                axis=k,
                level=j,
                n=len(sub),
                med=sub.stable.median(),
                q90=sub.stable.quantile(0.9),
                best=sub.stable.max(),
            )
            for prefix in ("r_", "a_"):
                col = sub[prefix + "gain"]
                row.update(
                    {
                        prefix + "q10": col.quantile(0.1),
                        prefix + "q50": col.median(),
                        prefix + "q90": col.quantile(0.9),
                        prefix + "max": col.max(),
                    }
                )
            row.update({key: int(sub[key].sum()) for key in columns})
            out["summary"].append(row)
    return c.join(out)


def run(data):
    check()
    params, g = matrix()
    src = c.strict(data)
    part = {}
    out = c.collection()
    for k, b, s in segments(src):
        part[k] = evaluate(s, params, b, out, k)
    return summarize(src, params, g, part, out["digests"])
