"""只归因既有两个单仓。将价格、排序、避弱、取消普通卖点和新增退出逐项开关。

权重是所有改动先后顺序中某个前置子集出现的频率。日净值对数差可按日期和因子相加。
不将这些对照回写原网格或用来找新的最优点。
"""

from __future__ import annotations

from math import comb
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import END, OUT, POOLS, SIDE, panel, window
from . import (
    condition_report as extra,
    conditioned,
    group,
    policy,
    portfolio,
    selection_risk,
    study,
    uncertainty,
)

FACTORS = ("lower", "upper", "gap", "avoid", "remove", "weak", "priority")
DESCRIPTIONS = (
    "突破下界从 6% 降至 5.5%",
    "信号涨幅上限 9.5%",
    "开盘上界从 9.5% 降至 3%",
    "信号收盘剔除跟随弱",
    "停用普通卖点",
    "持仓时跟随弱退出",
    "同群强优先",
)


def matrix(x):
    """每种收盘排序仅创建一遍。开盘限制只在撮合阶段使用。"""
    rows, plans, tests = [], {}, []
    f = x.obs.flags[:, 0]
    strong = (f & policy.CONFIRMED) != 0
    weak = (f & policy.WEAK) != 0
    for mask in range(1 << len(FACTORS)):
        low, cap, gap, gate, remove, follow, first = [
            bool(mask & (1 << i)) for i in range(len(FACTORS))
        ]
        args = low, cap, gate, first
        if args not in plans:
            ok = x.pct > (5.5 if low else 6.0)
            if cap:
                ok &= x.pct <= 9.5
            if gate:
                ok &= ~weak
            plan = np.full(len(x.p.days), -1, np.int32)
            for i in np.flatnonzero(ok):
                t = x.ids[i, 0]
                j = plan[t]
                if j == -1 or (first and strong[i] and not strong[j]):
                    plan[t] = i
            plans[args] = len(plans), plan
        # 普通退出开关与附加弱势退出相互独立，回撤与到期始终保留。
        sell = ((0, 8), (39, 19))[remove][follow]
        tests.append((plans[args][0], 8 if gap else 0, sell))
        rows.append(
            dict(
                source=x.source,
                mask=mask,
                low=5.5 if low else 6,
                high=9.5 if cap else None,
                gap=3 if gap else 9.5,
                pool=12 if first else 0,
                gate=4 if gate else 0,
                sell=sell,
            )
        )
    base = x.items
    modified = (*base[:3], np.stack([v[1] for v in plans.values()]), *base[4:])
    return modified, np.asarray(tests, np.int32), pd.DataFrame(rows)


def verify(x, q, logs, days):
    """与原规则、附加库和单仓账本交叉核对。"""
    grid = study.grid(source=x.source).set_index(["pool", "buy", "sell"])
    more = pd.read_parquet(conditioned.FOLDER / (x.source + ".parquet")).set_index(
        ["pool", "gate", "sell"]
    )
    n = 0
    for row in q.itertuples():
        if row.low == 6 and pd.isna(row.high) and row.gap == 9.5:
            ref = grid.loc[row.pool, row.gate, row.sell]
        elif row.low == 5.5 and row.high == 9.5 and row.gap == 3:
            ref = more.loc[row.pool, row.gate, row.sell]
        else:
            continue
        if not np.allclose(
            [row.total / 100, row.dd / 100, row.closed, row.wins],
            [ref.full_total, ref.full_dd, ref.full_closed, ref.full_wins],
            atol=1e-8,
            rtol=0,
        ):
            raise ValueError("未还原已知坐标 " + str(row.mask))
        n += 1
    if n != 32:
        raise ValueError("两端的对应坐标不齐")
    for mask, base in [
        (0, OUT / "p01/standard"),
        (63, extra.HERE / extra.tag(x.source, 0, 4, 19, 1)),
        (127, extra.HERE / extra.tag(x.source, 12, 4, 19, 1)),
    ]:
        if not np.allclose(
            logs[mask], selection_risk.series(base, days), atol=1e-9, rtol=0
        ):
            raise ValueError("无法还原单仓净值 " + str(mask))


def weights(n):
    """每个开关取其在 n! 个排列中的平均边际差。列为二进制掩码。"""
    if not 1 <= n <= len(FACTORS):
        raise ValueError("超出开关范围")
    a = np.zeros((n, 2**n))
    for i in range(n):
        flag = 1 << i
        for u in range(2**n):
            if u & flag:
                continue
            w = 1 / (n * comb(n - 1, u.bit_count()))
            a[i, u] -= w
            a[i, u | flag] += w
    return a


def split(q, logs, days, n):
    """净胜率按平仓，最大回撤取收盘峰谷。差值按百分点，正号为改善。"""
    size = 2**n
    w = weights(n)
    part = q.iloc[:size]
    log = logs[:size]
    effects = w @ log
    stats = np.stack([part.win, -part.dd], axis=1)
    change = w @ stats
    if not (
        np.allclose(effects.sum(axis=0), log[-1] - log[0], atol=1e-10, rtol=0)
        and np.allclose(change.sum(axis=0), stats[-1] - stats[0], atol=1e-8, rtol=0)
    ):
        raise ValueError("平均贡献无法加回总差异")
    edge = log.sum(axis=1)
    total = edge[-1] - edge[0]
    years = np.asarray([int(d[:4]) for d in days])
    for i, effect in enumerate(effects):
        bit = 1 << i
        standalone = edge[bit] - edge[0]
        last = edge[-1] - edge[(size - 1) ^ bit]
        details = uncertainty.resampled(effect, 20)
        yield dict(
            source=q.source.iat[0],
            pool=12 if n == 7 else 0,
            gate=4,
            factor=FACTORS[i],
            label=DESCRIPTIONS[i],
            log_diff=effect.sum(),
            share=100 * effect.sum() / total,
            win_points=change[i, 0],
            dd_points=change[i, 1],
            first_log=standalone,
            last_log=last,
            **{"y" + str(y): effect[years == y].sum() for y in sorted(set(years))},
            **details,
        )


def main():
    study.check_lock()
    p = panel(END)
    scope = window(p)
    days = p.days[slice(*scope)]
    assets = portfolio.make_inputs(p, END)
    data, changes = [], []
    for source in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        modified, tests, q = matrix(x)
        logs, check = selection_risk.returns(modified, tests, *scope, SIDE)
        q["total"] = check[:, 0] * 100
        q["dd"] = check[:, 1] * 100
        q["closed"] = check[:, 2].astype(int)
        q["wins"] = check[:, 3].astype(int)
        q["win"] = 100 * q.wins / q.closed
        if not np.allclose(
            q.total, 100 * np.expm1(logs.sum(axis=1)), atol=1e-7, rtol=0
        ):
            raise ValueError("日对数收益未复合到期末")
        verify(x, q, logs, days)
        data.append(q)
        for n in (6, 7):
            changes.extend(split(q, logs, days, n))
    for name, frame in [
        ("switches", pd.concat(data)),
        ("effects", pd.DataFrame(changes)),
    ]:
        frame.to_csv(extra.HERE / (name + ".csv"), index=False, encoding="utf-8-sig")
        print(name, len(frame))


if __name__ == "__main__":
    main()
