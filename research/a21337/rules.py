"""冻结的交易候选空间。顺序仅用于编码，同分先选代码小者。"""

import itertools
import numpy as np
import pandas as pd
from numba import njit, prange, set_num_threads

from .common import TAGS, folder, load, dump, save, OUT
from .panel import NAMES

STYLES = [
    "超跌修复",
    "放量启动",
    "平台突破",
    "趋势回踩",
    "群强补涨",
    "逆势领涨",
    "长下影反转",
    "缩量整理",
]
GROUPS = ["无群对照", "同伴扩散", "五日强群", "稳定核心", "弱转强", "高相关同向"]
SORTS = ["领涨", "滞涨", "群趋势", "量价位置"]
CAPS = (0, 150, 300, 500, 1100)
# 卖出参数完全交叉，持有 1 日时当晚所有卖出条件等价，只留一种。
EXITS = [(1, 0, 0, 0, 0)] + [
    (h, tp, sl, trig, trail)
    for h, tp, sl, trig, trail in itertools.product(
        (2, 3, 4, 6, 10), (0, 5, 10), (0, 5, 8), range(5), (0,)
    )
]
EXITS += [
    (h, 0, 0, trig, trail)
    for h, trig, trail in itertools.product((4, 6, 10), (0, 1, 2), (3, 5))
]
TRIGGERS = ["到期", "锁定同伴转弱", "破前5日线", "锁定同伴三日退潮", "市场或个股急弱"]
# 每个技术形态的参数为窗口、幅度档、确认档，另交叉成交额/价格档。
AXES = (len(STYLES), 3, 2, 2, 2, len(GROUPS), len(SORTS))
NRULE = int(np.prod(AXES))


def market(frame, sentiment=False):
    """两个历史段共同可重建的大盘指标。早期没有完整的情绪数据。"""
    m = frame
    a, u, d, b, e = m.advance, m.up_stop, m.down_stop, m.above20, m.e_ma20
    gates = {
        "不限": a >= 0,
        "涨停40": u >= 40,
        "涨停60": u >= 60,
        "涨停80": u >= 80,
        "涨停60宽度强": (u >= 60) & (a >= 0.5),
        "涨停60宽度弱": (u >= 60) & (a < 0.5),
        "普涨": a >= 0.65,
        "冰点": a <= 0.30,
        "修复": (a >= 0.50) & (m.advance_prev < 0.40),
        "上升趋势": (b >= 0.5) & (e > 0),
        "多头分歧": (b > 0.5) & (a < 0.45),
        "放量扩散": (m.market_vol > 1.1) & (a > 0.5),
        "空头反弹": (e < 0) & (a > 0.60),
        "封板优势": (u >= 50) & (u >= 5 * (d + 1)),
        "非恐慌": (d < 15) & (a > 0.35),
        "新高扩散": (m.break20 > 0.04) & (u >= 40),
    }
    if sentiment:
        assert m.score.gt(0).any() and m["count"].gt(0).any()
        for score, count in itertools.product((40, 50, 60, 70), (40, 60, 80, 100, 120)):
            gates[f"情绪{score}涨停{count}"] = (m.score >= score) & (
                m["count"] >= count
            )
    return list(gates), np.stack(list(gates.values())).astype(bool)


def describe(rule):
    f, w, level, c, b, g, s = map(int, np.unravel_index(rule, AXES))
    return dict(
        id=int(rule),
        style=STYLES[f],
        window=(5, 10, 20)[w],
        depth=level,
        confirm=c,
        liquid=b,
        group=GROUPS[g],
        ranking=SORTS[s],
    )


@njit(cache=True, inline="always")
def acceptable(f, w, level, c, x):
    r, body, loc = x[0], x[5], x[6]
    vol, ma, prev = x[9 + w], x[12 + w], x[19 + w]
    if f == 0:
        return (
            r > 0
            and body >= 0
            and loc > 0.55 + 0.15 * c
            and (prev < -4.0 - 3 * level if w != 1 else x[22] >= 2 + level)
        )
    if f == 1:
        return r > 3.5 + 2.1 * level and ma > 0 and vol > 1.25 + 0.50 * c and prev < 6.0
    if f == 2:
        return (
            r > 1.5 + 2 * level
            and loc > 0.65
            and vol > 1.1 + 0.4 * c
            and (x[15] if w < 2 else x[16]) > 0
            and ma > 1.0 + w
            and prev < 10
        )
    if f == 3:
        return (
            x[4] > 5 + 5 * level
            and x[14] > 0
            and -0.5 - c < ma < 2.5 + c
            and -2 < r < 3
            and body > 0
            and vol < 1.25
        )
    if f == 4:
        return (
            0 < r < 3.5
            and body >= 0
            and prev < -2 * level
            and loc > 0.50 + 0.2 * c
            and vol > 0.7
        )
    if f == 5:
        return (
            r > 3 + 2 * level
            and body > 1
            and loc > 0.65 + 0.15 * c
            and ma > 0
            and prev < 12.0
        )
    if f == 6:
        return (
            -3.0 < r < 3.0
            and prev < -3 - 3 * level
            and loc > 0.65 + 0.15 * c
            and body > 0
            and (x[17] if w < 2 else x[18]) < 6.0
            and vol > 1.0
        )
    return (
        x[4] > 4 + 4 * level
        and -1.8 < r < 2.0
        and vol < 0.95 - 0.2 * c
        and ma > 0
        and loc > 0.45
    )


@njit(cache=True, parallel=True)
def rank_all(features, eligible):
    n, m = eligible.shape
    choices = np.full((n, NRULE), -1, np.int16)
    for t in prange(n):
        scores = np.full(NRULE, -np.inf, np.float64)
        for j in range(m):
            if not eligible[t, j]:
                continue
            x = features[t, j]
            if not (
                x[7] >= 0.7
                and x[8] > 2
                and -9.8 < x[0] < 9.8
                and np.isfinite(x[4])
                and np.isfinite(x[9])
                and np.isfinite(x[2])
                and np.isfinite(x[5])
            ):
                continue
            large = int(x[7] >= 2 and x[8] >= 3)
            # 0 组不要求同群，排序也完全移除同群值，单独作为对照。
            g1, g3, g5, g20, b = x[28], x[29], x[30], x[32], x[33]
            groups = (
                True,
                g1 > 0 and b >= 0.5,
                g5 >= 3 and g20 > 0,
                x[27] == 1 and x[26] >= 0.5 and g5 > 0 and b >= 0.5,
                g1 >= 1 and g5 <= 1 and b >= 0.6,
                x[25] >= 0.5 and g1 > 0 and g3 > 0 and b >= 0.5,
            )
            lead = x[0] + 0.25 * x[2] + 2 * x[6]
            lag = -x[2] + 0.75 * x[0] + x[6]
            trend = -0.7 * x[0] + 0.2 * x[2]
            power = 2 * x[6] + min(x[9], 4.0) + 0.35 * x[5]
            support = g1 if np.isfinite(g1) else 0.0
            long_trend = (g5 if np.isfinite(g5) else 0.0) + 0.2 * (
                g20 if np.isfinite(g20) else 0.0
            )
            base_scores = (lead, lag, trend + 0.4 * x[4], power)
            group_scores = (
                lead + 0.7 * support,
                lag + long_trend,
                trend + long_trend + 3 * b,
                power + 2 * x[25] + b + 0.2 * support,
            )
            for f in range(8):
                for w in range(3):
                    for level in range(2):
                        for c in range(2):
                            if not acceptable(f, w, level, c, x):
                                continue
                            off = (((f * 3 + w) * 2 + level) * 2 + c) * 48
                            for liq in range(large + 1):
                                for g in range(6):
                                    if groups[g]:
                                        base = off + liq * 24 + g * 4
                                        for s in range(4):
                                            v = (
                                                base_scores[s]
                                                if g == 0
                                                else group_scores[s]
                                            )
                                            if v > scores[base + s]:
                                                scores[base + s] = v
                                                choices[t, base + s] = j
    return choices.T.copy()


def build(tag):
    feat, eligible = load(tag, "features"), load(tag, "eligible")
    assert feat.shape[2] == len(NAMES) == 36
    codes = load(tag, "graph_codes")
    assert np.all(codes[1:] > codes[:-1])
    names, gates = market(pd.read_csv(folder(tag) / "market.csv"), tag == "recent")
    picks = rank_all(feat, eligible)
    ix, day = np.where(picks >= 0)
    j = picks[ix, day]
    assert eligible[day, j].all()
    used = np.zeros_like(eligible)
    used[day, j] = True
    t, c = np.nonzero(used)
    lookup = np.full(eligible.shape, -1, np.int32)
    lookup[t, c] = np.arange(len(t))
    ev = np.where(
        picks >= 0, lookup[np.arange(picks.shape[1])[None, :], picks], -1
    ).astype("i4")
    save(
        tag,
        picks=picks,
        events=ev,
        event_t=t.astype("i2"),
        event_j=c.astype("i2"),
        gates=gates,
    )
    print(tag, "selected", len(ix), "unique", len(t), "gates", gates.sum(1), flush=True)
    dump(
        OUT / "space.json",
        dict(
            styles=STYLES,
            groups=GROUPS,
            ranking=SORTS,
            axes=AXES,
            gates=names,
            caps_bp=CAPS,
            exit_fields=["hold", "take", "stop", "trigger", "trail"],
            exit_parameters=EXITS,
            triggers=TRIGGERS,
            total=NRULE * len(gates) * len(CAPS) * len(EXITS),
        ),
    )


if __name__ == "__main__":
    set_num_threads(10)
    for tag in TAGS:
        build(tag)
