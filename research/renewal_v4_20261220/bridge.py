"""分开基准差的来源。相同交易的贡献差包含权重、价格、退出和后续现金路径，不能直接当作因果。"""

from __future__ import annotations

from math import factorial

import numpy as np

from . import account as e
from . import catalog, inputs, storage
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

# 先按原则取消同步换股，其余差额在相同的无换股模型内做全排列分摊。
GROUPS = dict(
    bids=[0, 1, 2, len(r.FAST), len(r.FAST) + 1, len(r.FAST) + 2],
    expiry=[i for i in range(3, len(r.FAST)) if i != 25],
    stage=[len(r.FAST) + i for i in range(3, len(r.FAST)) if i != 25],
    size=[25, len(r.FAST) + 25],
    allocate=list(range(2 * len(r.FAST), r.DIM)),
)
ALL = ("M40", "M45", "N45", "P45", "G45", "H45", "Peak", "B20", "B35")


def bridge(src, b, k, p, out):
    n = len(GROUPS)
    assert sorted(sum(GROUPS.values(), [])) == list(range(r.DIM))
    A = np.tile(r.vector(r.C45), (2**n, 1))
    dist = r.vector(p)
    for s in range(len(A)):
        for j, cols in enumerate(GROUPS.values()):
            if s & (1 << j):
                A[s, cols] = dist[cols]
    assert (A[-1] == dist).all()
    for mode in ("matched", "joint_late", "fiveKnown", "hard"):
        x = e.many(src, A, b, mode)[:, :5]
        x[:, 0] = np.log1p(x[:, 0])
        total = np.zeros(5)
        for j, name in enumerate(GROUPS):
            v = np.zeros(5)
            for m in range(len(x)):
                if m & (1 << j):
                    continue
                num = m.bit_count()
                val = (
                    (x[m | (1 << j)] - x[m])
                    * factorial(num)
                    * factorial(n - num - 1)
                    / factorial(n)
                )
                v += val
            total += v
            out["change"].append(
                dict(
                    tag=k,
                    start=b,
                    mode=mode,
                    item=name,
                    log_growth=v[0],
                    dd=v[1],
                    win=v[2],
                    closed=v[3],
                    sharpe=v[4],
                )
            )
        np.testing.assert_allclose(total, x[-1] - x[0], atol=1.0e-9)


def deals(src, b, k, p, g, ref, h, out, miss, base):
    pair = g.merge(
        h,
        on=["signal", "symbol", "buy"],
        how="outer",
        suffixes=("", "_base"),
        indicator=True,
    )
    pair["delta"] = pair.growth.fillna(0.0) - pair.growth_base.fillna(0.0)
    pair = pair.sort_values("delta", ascending=False)
    gap = g.growth.sum() - h.growth.sum()
    assert abs(pair.delta.sum() - gap) < 1.0e-9
    key = dict(tag=k, start=b, base=ref)
    out["pairs"].append(
        pair[
            [
                "signal",
                "symbol",
                "buy",
                "sell",
                "sell_base",
                "fraction",
                "fraction_base",
                "ret",
                "ret_base",
                "growth",
                "growth_base",
                "delta",
                "_merge",
            ]
        ].assign(**key)
    )
    pos = pair.delta[pair.delta > 1e-8]
    fixed = pair._merge == "both"
    a = miss[(miss.start == b) & (miss.tag == k)].copy()
    y = miss[(miss.start == b) & (miss.tag == ref)]
    z = a.merge(y, on=["signal", "buy", "symbol"], suffixes=("", "_ref"))
    m = np.log1p(z.gain) - np.log1p(z.gain_ref)
    meaningful = (abs(z.impact) > 1.0e-10) | (abs(z.impact_ref) > 1.0e-10)
    out["relative"].append(
        dict(
            **key,
            diff=gap,
            shared=int(fixed.sum()),
            plus=(pair._merge == "left_only").sum(),
            minus=(pair._merge == "right_only").sum(),
            common=pair.loc[fixed, "delta"].sum(),
            other=pair.loc[~fixed, "delta"].sum(),
            top=pos.iloc[:1].sum(),
            three=pos.iloc[:3].sum(),
            signal=int(pair.signal.iloc[0]),
            symbol=pair.symbol.iloc[0],
            all=len(z),
            active=meaningful.sum(),
            below=(m[meaningful] < 0).sum(),
            worst=m.min(),
            day=z.buy.iloc[m.argmin()],
        )
    )
    # 按两套账的单边贡献差依次去掉共同日期，重新走两套账。不是把整笔 PnL 抹掉。
    shock = e.faults(src.t)
    for n, t in enumerate(pair.head(5).itertuples(), 1):
        shock[src.lo(t.buy), 0] = -1
        one = c.stats(src, k, p, b, shock=shock)
        other = c.stats(src, ref, base[ref], b, shock=shock)
        out["drops"].append(
            dict(
                **key,
                n=n,
                added=t.buy,
                symbol=t.symbol,
                gain=one.gain,
                base_gain=other.gain,
                delta=np.log1p(one.gain) - np.log1p(other.gain),
                dd=one.dd,
                base_dd=other.dd,
            )
        )


def run(data):
    inputs.check()
    src = c.strict(data)
    plans = catalog.read()
    out = c.collection()
    base = {**c.base(data), "C45": r.C45}
    book = storage.get("performance", "deals")
    miss = storage.get("omission", "singles")
    for b, label in ((FIRST, "strict"), (DIRECT, "recent")):
        frame = book[book["sample"] == label]
        for k in ALL:
            p = plans[k]
            bridge(src, b, k, p, out)
            if k not in catalog.FOCUS:
                continue
            for ref in ("v4", "L35", "L45_U", "C45"):
                if k != ref:
                    deals(
                        src,
                        b,
                        k,
                        p,
                        frame[frame.tag == k],
                        ref,
                        frame[frame.tag == ref],
                        out,
                        miss,
                        base,
                    )
    return c.join(out)
