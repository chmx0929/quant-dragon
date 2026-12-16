"""基于昨日已知表现和今日市场状态选择策略。选择器不接收成交日、未来价格或退出路径。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange

from . import bank, routes, blend_grid as bg, gross, utility
from .common import init, table
from ..settings import require

STATES = (
    "统一",
    "多头",
    "半数站上20日线",
    "情绪50涨停50",
    "下行风险",
    "低温",
    "等权回暖",
)
BANDS = (63, 126, 252, 504, 0)
FAMILIES = (
    "全部",
    "技术",
    "模型",
    "同群优先",
    "财报支持",
    "同伴确认",
    "强同群",
    "冻结模型",
)
METHODS = (
    "首位",
    "前五",
    "前二十",
    "首个有效",
    "前二十正分",
    "一致两票",
    "一致三票",
    "多组共识",
)


@njit(cache=True, parallel=True)
def observations(wealth, count, wins, lookback, observed):
    # 在 t 日收盘进行比较时，收益序列仅截至 t-1。回撤按滚动窗口内高低点顺序计算。
    experts, n = wealth.shape
    result = np.zeros((experts, n, 3), np.float32)
    for j in prange(experts):
        high = 1.0
        draw = 0.0
        for t in range(1, n):
            d = t - 1
            v = wealth[j, d]
            if v <= 0:
                result[j, t, 0] = -1.0e6
                continue
            start = max(0, t - lookback) if lookback > 0 else 0
            if start == 0:
                high = max(high, v)
                draw = max(draw, 1.0 - v / high)
                loss = draw
                val = v
                n1 = count[j, d]
                w1 = wins[j, d]
            else:
                bottom = v
                loss = 0.0
                for u in range(d - 1, start - 2, -1):
                    earlier = wealth[j, u]
                    bottom = min(earlier, bottom)
                    loss = max(loss, 1.0 - bottom / earlier)
                val = v / wealth[j, start - 1]
                n1 = count[j, d] - count[j, start - 1]
                w1 = wins[j, d] - wins[j, start - 1]
            if observed[t]:
                result[j, t, 0] = np.log2(val)
                result[j, t, 1] = 10.0 * (w1 - 0.5 * n1) / (n1 + 20.0)
                result[j, t, 2] = 10.0 * loss
    return result


@njit(cache=True, parallel=True)
def rank_days(parts, count, proposals, families, groups, which):
    # 保持原编号作为同分时唯一的次排序，不读取今天的持仓收益或任何交易结果。
    n, days = proposals.shape
    result = np.full((len(families), 8, days), -1, np.int16)
    for t in prange(1, days):
        value = np.empty(n, np.float64)
        for j in range(n):
            a, b, d = parts[j, t, 0], parts[j, t, 1], parts[j, t, 2]
            value[j] = (
                a
                + b
                - d
                + (a if which == 1 else b if which == 2 else -d if which == 3 else 0.0)
            )
            if count[j, t - 1] <= 0 or a < -1.0e4:
                value[j] = -1.0e8
        order = np.argsort(-value, kind="mergesort")
        for f in range(len(families)):
            seen = 0
            votes = 0
            pick = np.empty(64, np.int32)
            stock = np.empty(64, np.int32)
            base = np.empty(64, np.int32)
            for expert in order:
                if value[expert] <= -1.0e7:
                    break
                if not families[f, expert]:
                    continue
                seen += 1
                j = proposals[expert, t]
                if j < 0:
                    if seen >= 64 and result[f, 3, t] >= 0:
                        break
                    continue
                if seen == 1:
                    result[f, 0, t] = expert
                if seen <= 5 and result[f, 1, t] < 0:
                    result[f, 1, t] = expert
                if seen <= 20 and result[f, 2, t] < 0:
                    result[f, 2, t] = expert
                    if value[expert] > 0.0:
                        result[f, 4, t] = expert
                if result[f, 3, t] < 0:
                    result[f, 3, t] = expert
                if seen > 64:
                    break
                if value[expert] > 0:
                    pick[votes] = expert
                    stock[votes] = j
                    base[votes] = groups[expert]
                    votes += 1
            largest = 1
            count3 = 2
            largest_group = 1
            for u in range(votes):
                total = 1
                unique = 1
                for h in range(u + 1, votes):
                    if stock[h] != stock[u]:
                        continue
                    total += 1
                    fresh = True
                    for v in range(u, h):
                        if stock[v] == stock[u] and base[v] == base[h]:
                            fresh = False
                            break
                    unique += int(fresh)
                if total > largest:
                    result[f, 5, t] = pick[u]
                    largest = total
                if total > count3:
                    result[f, 6, t] = pick[u]
                    count3 = total
                if unique > largest_group:
                    result[f, 7, t] = pick[u]
                    largest_group = unique
    return result


def memberships(spec):
    tech = spec.kind.eq("lagged")
    groups = pd.factorize(tech.astype(int).astype(str) + "|" + spec.setup, sort=True)[0]
    families = [
        np.ones(len(spec), bool),
        tech,
        ~tech,
        spec["mode"].eq("priority"),
        spec["mode"].eq("backed"),
        spec["mode"].eq("agree"),
        spec["mode"].eq("clear"),
        spec.kind.eq("locked"),
    ]
    flags = np.stack(families).astype(bool)
    good = flags.any(axis=1)
    return flags[good], groups, np.array(FAMILIES)[good].tolist()


def compute(
    b, early=False, stop=None, names=STATES, windows=BANDS, weights=tuple(range(4))
):
    n = stop or b.size[1]
    universe = np.flatnonzero(b.book.kind.ne("mix"))
    flags, groups, labels = memberships(b.book.loc[universe])
    proposals = b.picks[universe, :n].copy()
    all_days = np.broadcast_to(universe[:, None], proposals.shape).astype(np.int32)
    common = bank.evaluate(b, all_days, stop=n)
    baseline = {k: observations(*common, k, np.ones(n, bool)) for k in windows}
    rows = []
    outputs = []
    start = perf_counter()
    for state in names:
        if state != "统一":
            on = b.states[state].to_numpy(bool)[:n]
            blocks = [
                bank.evaluate(b, np.where(use[None, :], all_days, -1), stop=n)
                for use in (on, ~on)
            ]
        for k in windows:
            feat = baseline[k]
            if state != "统一":
                pos = observations(*blocks[0], k, on)
                neg = observations(*blocks[1], k, ~on)
                feat = feat * 0.5 + (pos + neg) * 0.5
            for w in weights:
                choices = rank_days(feat, common[1], proposals, flags, groups, w)
                for fi, label in enumerate(labels):
                    for h, method in enumerate(METHODS):
                        rows.append(
                            dict(
                                state=state,
                                window=k,
                                weight=utility.CHOICES[w],
                                family=label,
                                method=method,
                            )
                        )
                        seq = choices[fi, h]
                        outputs.append(
                            np.where(seq >= 0, universe[seq], -1).astype(np.int16)
                        )
        if state != "统一":
            del blocks
        print(
            "selectors", state, len(rows), round(perf_counter() - start, 2), flush=True
        )
    return pd.DataFrame(rows), np.stack(outputs)


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--label", default="menu")
    c.add_argument("--early", action="store_true")
    c.add_argument("--fast", action="store_true")
    opt = c.parse_args()
    init()
    with bg.active("proxy" if opt.early else "lagged"):
        b = bank.restore(opt.label)
        require((b.dates[0] < "20220101") == opt.early, "时间区间指定错误")
        dest = (
            gross.DIR
            / "switch"
            / opt.label
            / ("dynamic_smoke" if opt.fast else "dynamic")
        )
        config, roster = compute(
            b,
            names=STATES[:2] if opt.fast else STATES,
            windows=(252,) if opt.fast else BANDS,
        )
        require(not (roster[:, 0] >= 0).any(), "首日不得提前使用收益")
        selection = (
            (config.state == "统一")
            & (config.window == 252)
            & (config.weight == "combined")
            & (config.family == "全部")
        )
        preset = {
            m: int(config[selection & config.method.eq(m)].index[0])
            for m in ("首位", "前二十正分", "多组共识")
        }
        table(dest / "prespecified.csv", config.loc[list(preset.values())])
        routes.ranked(b, roster, config, dest, declared=preset)
