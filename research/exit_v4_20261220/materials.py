"""各表来自已验摘要的日账。仅在报告端排列和四舍五入，缺项空置。"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from . import allpaths as ap
from . import design as d
from . import suite
from .publication import (
    ALL,
    MAIN,
    NAMES,
    begin,
    blob,
    csv,
    labeled,
    link_table,
    pc,
    rank,
)

G = d.b.G
KK = "Four_H_Kpair"
GK = "Four_H_G50"
Q = "Q_KK_even"
UG = "U_KK_free_gain"
US = "U_KK_free_score"
ST = "ST_KK_free_reg"
FAST = "B_KK_atr50_25"
PAIRS = MAIN[4:]
ADD = (
    "Q_KK_fixed",
    "Q_KK_drift",
    "Q_KK_signal",
    "Q_GK_even",
    "ST_KK_spread_reg",
    "B_KK_atr33_25",
)
CAND = (*PAIRS, *ADD)


def pick(src, **fields):
    yes = np.ones(len(src), bool)
    for k, v in fields.items():
        yes &= src[k].eq(v).to_numpy()
    return src.loc[yes]


@lru_cache(None)
def read(key, folder="challenge"):
    return suite.table(key, folder)


def get(key, folder="challenge", **fields):
    y = pick(read(key, folder), **fields)
    return y.set_index("tag", verify_integrity=True)


def order(df, keys=MAIN):
    return df.loc[[k for k in keys if k in df.index]]


def num(x):
    return f"{x:.3f}" if pd.notna(x) else "—"


def ratio(r):
    return f"{pc(r.gain)} / {pc(r.dd)}"


def st(r):
    return f"{pc(r.gain)} / {pc(r.dd)} / {num(r.sharpe)}"


def named(keys, cols, fn):
    return link_table(["方案", *cols], [[NAMES.get(k, k), *fn(k)] for k in keys])


def pack(sections):
    return blob("\n\n".join(s.strip() for s in sections))


def trigger(r):
    assert (r.state, r["where"]) == (0, 0)
    actions = []
    unit = "A" if r.scaled else "%"
    for part in [1, 2]:
        f = r["first" if part == 1 else "second"]
        if not f:
            continue
        a = []
        if r[f"day{part}"]:
            a.append(f"第{r[f'day{part}']}天" + ("↑" if r.time_lift else ""))
        if r[f"win{part}"]:
            a.append(f"+{r[f'win{part}']:g}{unit}")
        if part == 1 and r.loss1:
            a.append(f"−{r.loss1:g}{unit}")
        actions.append("或".join(a) + f" 卖{f}%")
    if r.stop:
        actions.append(f"−{r.stop:g}{unit}清余")
    if r["take"]:
        actions.append(f"+{r['take']:g}{unit}清余")
    if r.pull:
        actions.append(
            (f"先涨{r.lock:g}{unit}再" if r.lock else "") + f"回落{r.pull:g}{unit}清余"
        )
    if r.clock:
        typ = {
            1: "未创新高",
            2: "非正",
            3: "均价失守",
            5: "新机会且回落",
            7: "累计波动",
        }[r.clock]
        term = (
            f"{r.lookback}A"
            if r.clock == 7
            else ""
            if r.clock == 5
            else f"{r.lookback}日"
        )
        actions.append(f"第{r.start}天起" + term + typ + ("↑" if r.clock_lift else ""))
    return "，".join(actions) or "到期"


def parameters():
    p = rank(ap.gather("policy", ALL), ["effective", "side"])
    assert len(p) == 92 and p.effective.eq(0).all() and p.wait.eq(2).all()
    z = labeled(p)
    z["左侧活跃份额%"] = p.middle + p["shift"]
    z["左侧稀疏份额%"] = p.middle - p["shift"]
    z["领涨提前退出"] = p.apply(trigger, axis=1)
    info = ap.overview()
    data = []
    for k, pair in z.groupby("tag", sort=False):
        for i, r in pair.iterrows():
            a, b = r["左侧活跃份额%"], r["左侧稀疏份额%"]
            if r.side == 1:
                a, b = 100 - a, 100 - b
            split = f"{a}%" if a == b else f"{a}/{b}%（{r.span}日）"
            data.append(
                [
                    NAMES[k] if r.side == 0 else "↳",
                    r["name"],
                    split,
                    f"{r.leader}/{r.breakout}",
                    r.life,
                    r["领涨提前退出"],
                    f"{r.life_b}日/{r.trail_b}%",
                    r.lift,
                ]
            )
    tags = [i for i in ALL if i in set(z.tag)]
    policies = pack(
        [
            begin("每侧如何开仓和平仓"),
            "以下是 46 个固定双单仓标签，按左、右顺序成对列出。[参数原表](parameters.csv)保留完整字段、策略标识和中文说明。[详细方法](METHOD.md)给出预算、成交、提价及状态时点。v4、W、K15W 和含补充仓的原均衡沿用[前次定义](../duo_v4_20261220/METHOD.md)，不拆成两套独立仓。",
            "HK 是防守 K，HK15W 是防守 K15W。资金是该侧在整户本金中的目标百分比，双值依次为活跃、稀疏，窗口截至信号前一日。折价依次为领涨、突破，提价及折价单位均为基点。突破列为上限及回撤线。A 为信号日固定的 10 日真实波幅百分比。↑ 表示平静时可按到期规则提价。到期数字包含买日，所有触发均从次日尝试执行。",
            "提前退出栏写分批时，卖出原始股数的指定比例，每批只触发一次。三个收盘参考分别是成本、成本及收盘的历史最高值、指定天数前的收盘。新机会指合并信号日有首名，不读取次日成交，不要求该候选最终能买。同日整仓退出优先。时钟退出均清空未触发部分。未成交的早批继续按原限价时钟延卖。",
            link_table(
                [
                    "方案",
                    "侧别",
                    "资金",
                    "买折价",
                    "领涨上限",
                    "领涨提前退出",
                    "突破",
                    "提价",
                ],
                data,
            ),
            "## 代号和实际触发",
            "第 6 日触发与第 6 日成交的分母均为已平仓领涨的买入金额，按买入前整户净值标准化，分批按股数拆分。名义期限不同仍可能同日实际成交。顺序重选的生效日和训练截止日见[首次顺序检查](sequence/switches.csv)和[分散组检查](portfolios/switches.csv)。",
            link_table(
                ["代号", "方案", "第 6 日触发", "第 6 日成交", "前三笔对数贡献"],
                [
                    [
                        k,
                        NAMES[k],
                        pc(info.loc[k].trigger6),
                        pc(info.loc[k].sale6),
                        pc(info.loc[k].top3),
                    ]
                    for k in ALL
                ],
            ),
        ]
    )
    assert len(tags) == 46
    return {"POLICIES.md": policies, "parameters.csv": csv(z)}
