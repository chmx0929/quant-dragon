"""开放式入场条件。价格单位为百分数，成交额为亿元。无信号的日子保留为空。"""

from itertools import product
import numpy as np
import pandas as pd
from numba import njit
from ..settings import require

TYPES = (
    "前高突破",
    "均线收复",
    "缩量回踩",
    "下影承接",
    "前低反转",
    "低波扩张",
    "强势中继",
    "放量启动",
    "冲高后分歧",
    "涨停后换手",
    "早期领涨",
    "强群补涨",
    "量缩止跌",
    "顺势横盘",
    "超跌修复",
    "相对抗跌",
    "动量加速",
    "回落再起",
)
WINDOWS = (5, 10, 20)
STRENGTH = (0, 1, 2)
FORMS = list(product(TYPES, WINDOWS, STRENGTH))
QUALITY = ("全池", "流动", "中小盘", "强群优先")
THEMES = (
    "只验归属",
    "指数上行",
    "多头",
    "同伴上行",
    "五日强势",
    "回调",
    "同伴未转弱",
    "联动确认",
)
SORT = (
    "趋势",
    "低位承接",
    "群内领先",
    "群内补涨",
    "相关性",
    "强度与位置",
    "缩量",
    "业务加权",
)
GAPS = (0, 150, 300, 500, 1100)


# 无高开上限使用 11%，仍禁止涨停价买入。
def coordinates():
    rows = []
    for h, (kind, w, s) in enumerate(FORMS):
        for q, c, r in product(QUALITY, THEMES, SORT):
            rows.append((kind, w, s, q, c, r, h))
    return pd.DataFrame(
        rows,
        columns=[
            "setup",
            "window",
            "level",
            "quality",
            "concept_gate",
            "ranking",
            "form",
        ],
    )


def markets(m):
    # 日期顺序为市场交易日，无未来值。所有过滤只影响当晚的新计划。
    up = m.advance
    f = m.above20
    hot = m.score
    count = m["count"]
    gates = {
        "不限": np.ones(len(m), bool),
        "原双门": (hot >= 40) & (count >= 50),
        "非多头": ~m.bull,
        "多头": m.bull,
        "多头双门": m.bull & (hot >= 40) & (count >= 50),
        "原双门非多头": ~m.bull & (hot >= 40) & (count >= 50),
        "强情绪": hot >= 65,
        "情绪回落": (hot >= 25) & (hot < 55),
        "低情绪": hot < 35,
        "涨停多": count >= 75,
        "跌停少": m.down_stop <= 10,
        "均线上行": (m.e_ma20 > 0) & (m.m_ma20 > 0),
        "指数回调": (m.e5 < 0) & (m.e20 > 0),
        "宽度反弹": (up > 0.50) & (m.advance_prev < 0.40),
        "宽度扩张": (f > m.above20_prev) & (up >= 0.55),
        "宽度过冷": (f < 0.36) & (up > 0.40),
        "领涨扩散": (m.over5 > 0.04) & (m.down_stop < 18),
        "普涨": up >= 0.65,
        "普跌": up < 0.35,
        "温和": (up >= 0.35) & (up < 0.65),
        "缩量": m.market_vol < 0.88,
        "放量": m.market_vol > 1.15,
        "指数保护": (m.e20 > -4) & (m.down_stop < 25),
        "趋势未破": (m.m_ma20 > 0) | (m.e_ma5 > 0),
        "新高扩散": m.break20 >= 0.04,
        "情绪和宽度": (hot >= 45) & (up > 0.45),
        "企稳": (m.e_ma5 > 0) & (m.e_ma20 < 0),
        "高低差": (m.dispersion > 2.4) & (m.down_stop < 25),
    }
    for threshold, minimum in product((30, 50, 70), (30, 50, 80)):
        gates[f"情绪{threshold}涨停{minimum}"] = (hot >= threshold) & (count >= minimum)
    require(
        len(gates) == 37 and all(len(x) == len(m) for x in gates.values()), "市场轴变化"
    )
    return list(gates), np.asarray(list(gates.values()), dtype=bool)


def shapes(x):
    # 三档强度分别给宽松、中性、严格入口。避免把放量、向上突破设为所有形态共同条件。
    a = {k: x[k].to_numpy() for k in x}
    r = a["r1"]
    loc = a["location"]
    body = a["body"]
    lower = a["lower"]
    vol = a["vol5"]
    ma20 = a["ma20"]
    rs = r - a["c_r1"]
    pv = a["ret_y"]
    up5 = a["up5"]
    near = a["recent_hit"]
    gates = {}
    for w in WINDOWS:
        high = a["high" + str(w)]
        ma = a["ma" + str(w)]
        ret = a["r" + str(w)]
        v = a["vol" + str(w)]
        old = a["before" + str(w)]
        touch = a["touch" + str(w)]
        for h in STRENGTH:
            # 水平和相对门槛均已知于收盘。高点和均线不包含今日。
            rules = [
                (high > h * 0.6) & (loc >= 0.50 + h * 0.14) & (r > 0),
                (old <= 0) & (ma > 0) & (r > h * 1.75) & (loc > 0.42),
                (ret > -2 + 3 * h)
                & (touch <= 1.5 - h * 0.6)
                & (ma >= -2.0)
                & (v <= 1.2 - h * 0.20)
                & (r <= 2),
                (lower >= 1 + h * 0.8)
                & (loc >= 0.55 + h * 0.12)
                & (touch <= 0)
                & (r > -4.7),
                (a["low5"] <= 3.2 - h * 0.65)
                & (r >= 0.2 + h * 0.3)
                & (old < -h)
                & (body > 0),
                (a["width5"] < 12 - 2 * h)
                & (r >= 2 + h)
                & (v >= 1.2 + 0.4 * h)
                & (ma > 0),
                (ret >= 3 + 2 * h)
                & (ret - r > 5 + 3 * h)
                & (r >= -3.5)
                & (r <= 1.5)
                & (v < 1.2),
                (r > 3 + 1.3 * h) & (v > 1.15 + 0.3 * h) & (ma > 0) & (old < 4.0),
                (pv >= 3 + h)
                & (r >= -4.5)
                & (r <= 0.8)
                & (loc >= 0.40 + 0.12 * h)
                & (ma > 0),
                (near >= 1)
                & (r > -3)
                & (r < 5)
                & (v >= 0.6 + 0.2 * h)
                & (ma >= -2)
                & (loc > 0.45),
                (r > 4.0 + h) & (ret - r <= 3) & (rs > 1 + h) & (loc > 0.5),
                (a["companions"] > 1 + h * 0.8)
                & (r < 2)
                & (r > -2.5)
                & (ma > -4.0)
                & (ret < a["c_r5"] + 1),
                (pv < 0)
                & (vol < 1 - h * 0.15)
                & (r >= -0.5)
                & (r < 2.5)
                & (old < 0)
                & (body >= 0),
                (ma > 0)
                & (ma20 > 0)
                & (a["slope20"] > 0)
                & (np.abs(r) < 1.8 - 0.35 * h)
                & (a["width5"] < 12 - 2 * h),
                (ret - r < -5.0 - 3 * h) & (r > 0) & (body >= 0) & (loc > 0.55),
                (a["c_r1"] < -0.5) & (rs >= 2 + h) & (ma >= 0) & (r < 8),
                (ret > 3 + 2 * h)
                & (r > 1 + h)
                & (a["r3"] > 0)
                & (loc > 0.55)
                & (up5 >= 2),
                (high < -2)
                & (ma >= 0)
                & (pv < 0)
                & (body >= 1 + h * 0.7)
                & (r > 0)
                & (a["vol_y"] < 1.2),
            ]
            require(len(rules) == len(TYPES), "形态数量不符")
            for kind, condition in zip(TYPES, rules, strict=True):
                gates[kind, w, h] = condition
    return np.ascontiguousarray(np.column_stack([gates[c] for c in FORMS]))


def filters(x):
    v = x.mv
    r = x.r1
    amt = x.amount
    ok = x.weak == 0
    qualities = [
        np.ones(len(x), bool),
        (amt >= 1.0) & (x.price >= 3.0) & (r < 9.8),
        (amt >= 0.7) & (v <= 800) & (x.price > 2.0) & ok,
        (amt >= 1.0) & ok & (x.strong == 1) & (v <= 1500),
    ]
    gates = [
        np.ones(len(x), bool),
        (x.c_ma5 > 0) & (x.c_r5 > 0),
        x.c_bull > 0,
        (x.companions > 0) & (x.participation >= 0.5),
        (x.c_r5 >= 3.0) & (x.c_ma20 > 0),
        (x.c_r1 < 0) & (x.c_r20 > 0),
        (x.companions >= -0.5) & (x.weak == 0),
        (x.clear == 1) & (x.theme_n >= 2) & (x.companions > 0),
    ]
    return np.column_stack(qualities), np.column_stack(gates)


def ranks(x):
    # 评分只作同日排序。数值同分时按代码升序。
    def col(name, lo, hi):
        return x[name].fillna(0.0).clip(lo, hi).to_numpy(np.float64)

    lead = col("r1", -10, 10)
    other = col("companions", -6, 6)
    m5 = col("c_r5", -12, 12)
    m20 = col("c_r20", -30, 30)
    position = col("location", 0, 1)
    ratio = col("vol5", 0, 5)
    strength = col("strong", 0, 1) - col("weak", 0, 1)
    rho = col("corr_best", 0, 1) + col("corr_second", 0, 1)
    leader = col("r5", -15, 15)
    trend = m5 + 0.20 * m20
    scores = [
        trend - 0.7 * lead + 0.2 * leader + 3 * strength,
        -col("low20", 0, 25) + 3 * position + col("lower", 0, 4) + other,
        lead + 0.25 * leader + 2 * position + strength + 0.7 * other,
        other - lead + trend * 0.35 + 0.5 * strength + 0.5 * col("body", -5, 5),
        10 * rho + 3 * strength + 2 * other + 3 * col("participation", 0, 1),
        4 * position + lead * 0.5 + other * 0.8 + trend * 0.25 - 2 * col("upper", 0, 3),
        0.4 * trend + 2 * position - 3 * ratio + 1.2 * strength,
        0.35 * trend
        + other
        + 2 * strength
        + 5 * col("verified", 0, 1)
        + 4 * col("ratio", 0, 1)
        + 2 * rho,
    ]
    require(len(scores) == len(SORT), "排序映射不符")
    return np.column_stack(scores).astype(np.float32)


@njit(cache=True)
def select(t, j, base, quality, gate, score, left, right):
    nshape = base.shape[1]
    nq = quality.shape[1]
    ng = gate.shape[1]
    nr = score.shape[1]
    width = nshape * nq * ng * nr
    best = np.empty(width, np.float32)
    selected = np.full((right - left, width), -1, np.int16)
    prev = -1
    for i in range(len(t)):
        d = t[i] - left
        if d != prev:
            best[:] = -np.inf
            prev = d
        for b in range(nshape):
            if not base[i, b]:
                continue
            for q in range(nq):
                if not quality[i, q]:
                    continue
                for g in range(ng):
                    if not gate[i, g]:
                        continue
                    offset = ((b * nq + q) * ng + g) * nr
                    for k in range(nr):
                        value = score[i, k]
                        if value > best[offset + k]:
                            best[offset + k] = value
                            selected[d, offset + k] = j[i]
    return selected.T.copy()
