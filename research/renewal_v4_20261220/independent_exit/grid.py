"""全交叉检验。两侧决策不读新股信息。只在计划发出时使用自己的首名资料。"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from time import monotonic

import numpy as np
import pandas as pd

from .. import account, catalog, inputs, pair, rules, score, secondary
from .. import common as c
from ..inputs import DIRECT, FIRST

ROOT = Path(__file__).resolve().parent
DIGEST = "b3d618e1f8c4d997c3199503774f550fb4aa06850d2ffec7f10b97580818ee1b"
# 一项就是一整套事先定义的档位，不把每个数字说成独立测试。
FAST = (("G45", "H45"), ("M40", "M40"), ("P45", "P45"))
BID = ((60, 40, 60, 50), (50, 20, 50, 10), (50, 50, 50, 50))
EARLY = ((4, 3), (4, 4), (5, 3))
ASK = ((40, 25, 2), (25, 25, 1), (0, 0, 0))
LATE = ((6, 4), (7, 4), (8, 4), (7, 5))
SHARE = (50, 67, 80)
# 首份触发方法、距慢侧基准到期提前几日开始、余份提前几日开始检查三日转弱。
SPLIT = ((4, 1, 1), (4, 2, 0), (2, 2, 1), (3, 1, 0), (5, 3, 2), (6, 2, 1))
# 风格、持仓指标、持仓门、市况门、加档步长。只为慢侧领涨第二份续期。
EXTRA = ((0, 2, 0, 0, 0), (1, 12, 10, -20, 0), (2, 2, 40, -10, 25), (5, 6, 10, -10, 10))
# 历史跨度、倾斜、半宽、资金方法。最后一种只看市况。
FUND = (
    (20, 40, 20, 0),
    (20, 45, 0, 0),
    (22, 40, 20, 0),
    (21, 40, 40, 0),
    (20, 30, 20, 0),
    (20, 40, 20, 1),
)
AXES = dict(
    fast=FAST,
    bid=BID,
    early=EARLY,
    ask=ASK,
    late=LATE,
    share=SHARE,
    split=SPLIT,
    extra=EXTRA,
    fund=FUND,
)
SHAPE = tuple(map(len, AXES.values()))
SIZE = int(np.prod(SHAPE))
assert SIZE == 139968
CUTS = {"Past": FIRST, "R1": FIRST, "R2": DIRECT, "R3": 20260101}
NAMES = {"I": "all", "IS": "smooth", "IM": "market", "Max": "raw"}


def check():
    inputs.check()
    assert (
        sha256((ROOT / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        == DIGEST
    )


def matrix():
    """每行按该笔开仓信号日的分支挑选一套参数，旧仓永远沿用自己的行。"""
    g = np.indices(SHAPE, dtype=np.int32).reshape(len(SHAPE), -1)
    codes = dict(zip(AXES, g, strict=True))

    def values(k):
        return np.asarray(AXES[k], dtype=np.int32)[codes[k]].T

    p = catalog.read()
    params = np.array([[rules.vector(p[u]), rules.vector(p[v])] for u, v in FAST])[
        codes["fast"]
    ].copy()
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
    fill(
        right,
        [19, 20, 21, 22, 23],
        [values("share"), np.maximum(4, life - u), life - v, 3, method],
    )
    style, hold, h, m, step = values("extra")
    fill(
        right,
        [8, 9, 10, 11, 12, 13, 14, 15, 28],
        [style, hold, 7, h, m, np.where(style > 0, 3, 0), step, 0, 0],
    )
    span, power, width, method = values("fund")
    fill(w, list(range(7)), [span, power, width, 1, method, 50, 0])
    assert (params[:, 0, 29:] == params[:, 1, 29:]).all()
    assert (params[:, :, [25, 54]] == 100).all()
    assert (
        np.all(right[:, :, 23] > 1)
        and np.all(right[:, :, 19] > 0)
        and np.all(left[:, :, 19] == 0)
    )
    assert min(right[:, :, 21].ravel()) > 3 and np.all(right[:, :, 20] < right[:, :, 3])
    return (
        np.ascontiguousarray(params[:, :, :58].reshape(SIZE, 2, 2, 29)),
        np.ascontiguousarray(w),
    ), pd.DataFrame(codes)


def fixed(par, j):
    p, w = par
    return tuple(rules.parse(np.r_[p[j, k].ravel(), w[j, k]]) for k in (0, 1))


def evaluate(src, params, b, out, label):
    n = len(src.days) - src.lo(b)
    print("评分", label, int(src.days[src.lo(b)]), int(src.days[-1]), n, flush=True)
    agg = np.zeros(SIZE)
    cols = {}
    for mode, power in (("matched", 0.5), ("late", 0.25), ("five", 0.25)):
        a = secondary.batch(src, params, b, mode)
        assert not np.any(a[:, 13:15])
        agg += power * (score.value(a, n) - 0.15 * np.clip(a[:, 9], 0, 1))
        if mode == "matched":
            for name in (
                "gain",
                "win",
                "dd",
                "sharpe",
                "top3",
                "extended",
                "split_sales",
                "n",
            ):
                cols[name] = a[:, account.NAMES.index(name)]
        else:
            cols[mode + "_gain"] = a[:, 0]
        digest = sha256(np.rint(a * 1.0e8).astype("<i8").tobytes()).hexdigest()
        out["digests"].append(
            dict(
                stage=label,
                mode=mode,
                begin=int(src.days[src.lo(b)]),
                end=int(src.days[-1]),
                days=n,
                positions=len(a),
                digest=digest,
            )
        )
    cols["raw"] = agg
    return pd.DataFrame(cols)


def stable(x):
    """单项换档的均值，显式枚举一个位置验证轴顺序及权重。"""
    y = x.reshape(SHAPE)
    axes = [
        np.broadcast_to(y.mean(axis=k, keepdims=True), SHAPE).ravel()
        for k in range(y.ndim)
    ]
    sm = np.array(axes)
    ans = 0.2 * x + 0.5 * sm.mean(axis=0) + 0.3 * sm.min(axis=0)
    for j in (0, 41721, SIZE - 1):
        idx = list(np.unravel_index(j, SHAPE))
        means = np.array(
            [
                y[tuple(idx[:k] + [slice(None)] + idx[k + 1 :])].mean()
                for k in range(len(SHAPE))
            ]
        )
        assert abs(ans[j] - 0.2 * x[j] - 0.5 * means.mean() - 0.3 * means.min()) < 1e-10
    return ans


def leader(X, scope):
    smooth = (X.fund != 1) & (X.extra != 0)
    ok = dict(
        all=np.ones(len(X), bool),
        smooth=smooth,
        market=smooth & (X.fund == 5),
        raw=np.ones(len(X), bool),
    )[scope]
    field = "raw" if scope == "raw" else "stable"
    return int(X.loc[ok, field].round(10).idxmax())


def describe(out, X, params, tag, scope, when):
    j = leader(X, scope)
    row = X.loc[j].to_dict()
    out["selection"].append(dict(tag=tag, scope=scope, at=when, row=j, **row))
    for leg, p in enumerate(fixed(params, j)):
        out["config"].append(dict(leg=leg, **rules.save(tag, p)[0]))
    return j


def schedules(src, config):
    choices = {}
    for tag, g in config.groupby("tag", sort=False):
        assert list(g.leg) == [0, 1]
        choices[tag] = tuple(rules.parse(v) for v in g[rules.COLUMNS].to_numpy())
    ans = {k: pair.combine(src, *choices[k]) for k in ["Past", *NAMES]}
    days = [FIRST, DIRECT, 20260101]
    seq = [choices[k] for k in ("R1", "R2", "R3")]
    roll = {0: seq[0][0]}
    last = roll[0]
    for j in np.flatnonzero(src.t.code >= 0):
        loc = max(0, np.searchsorted(days, src.days[j], side="right") - 1)
        now = seq[loc][src.t.leg[j]]
        if now != last:
            last = roll[int(src.days[j])] = now
    ans["Roll"] = roll
    return ans


def run(data):
    check()
    started = monotonic()
    out = c.collection()
    params, g = matrix()
    src = c.strict(data)
    for k, stop in CUTS.items():
        # 先切断历史再评分，训练终值有未完结的股票也止于当时的收盘。
        train = src.trim(stop)
        assert train.days[-1] < stop and len(train.t.bars) == len(train.days)
        b = train.days[0 if k == "Past" else -726]
        z = evaluate(train, params, b, out, k)
        x = pd.concat([g, z], axis=1)
        x["stable"] = stable(x.raw.to_numpy())
        j = describe(out, x, params, k, "all", int(data.days[data.lo(stop)]))
        model = pair.combine(train, *fixed(params, j))
        stat = account.run(train, model, b)[0]
        assert abs(x.gain.iloc[j] - stat.gain) < 1.0e-9
        print(k, j, "秒", round(monotonic() - started, 1), flush=True)
    reg = evaluate(src, params, FIRST, out, "reg")
    auc = evaluate(src, params, DIRECT, out, "auc")
    full = pd.concat([g, reg.add_prefix("r_"), auc.add_prefix("a_")], axis=1)
    full["raw"] = 0.4 * reg.raw + 0.6 * auc.raw
    full["stable"] = stable(full.raw.to_numpy())
    for key, scope in NAMES.items():
        describe(out, full, params, key, scope, 0)
    chosen = pd.DataFrame(out["selection"])
    assert len(src.days) == 2409
    for j in sorted(set(chosen.row) | set(range(0, SIZE, 3101))):
        plan = pair.combine(src, *fixed(params, j))
        for b, pref in ((FIRST, "r_"), (DIRECT, "a_")):
            row = account.run(src, plan, b)[0]
            for key in ("gain", "dd", "win", "sharpe", "top3", "extended", "n"):
                assert abs(row[key] - full[pref + key].iloc[j]) < 1e-8
    from .. import tables

    refs = tables.data("performance", "summary")

    def comparison(k, name):
        v = refs[(refs.tag == k) & (refs["sample"] == name)].iloc[0]
        col = "r_" if name == "strict" else "a_"
        z = full
        return (z[col + "gain"] > v.gain + 1.0e-9), (
            z[col + "sharpe"] > v.sharpe + 1.0e-9
        ) & (z[col + "dd"] <= v.dd + 1.0e-9) & (z[col + "win"] >= v.win - 1.0e-9)

    for k in ("v4", "L45_U", "GH45"):
        ra, rr = comparison(k, "strict")
        ba, br = comparison(k, "recent")
        full[k + "_gain"] = ra & ba
        full[k + "_risk"] = ra & rr & ba & br
    for key, opts in [("any", [-1])] + [(k, range(len(x))) for k, x in AXES.items()]:
        for j in opts:
            part = full if key == "any" else full[full[key] == j]
            row = dict(
                axis=key,
                level=j,
                n=len(part),
                med=part.stable.median(),
                q90=part.stable.quantile(0.9),
            )
            for pref in ("r_", "a_"):
                col = part[pref + "gain"]
                row.update(
                    {
                        pref + "q10": col.quantile(0.1),
                        pref + "q50": col.median(),
                        pref + "q90": col.quantile(0.9),
                        pref + "max": col.max(),
                    }
                )
            for k in ("v4", "L45_U", "GH45"):
                for suffix in ("_gain", "_risk"):
                    row[k + suffix] = int(part[k + suffix].sum())
            out["summary"].append(row)
    out["top"].append(full.nlargest(30, "stable").rename_axis("row").reset_index())
    return c.join(out)
