# -*- coding: utf-8 -*-
"""因子有效性评估：IC / ICIR / Newey-West t / 分位价差 / 单调性 / 覆盖度。

为什么不是「算个 IC 均值就完事」
------------------------------
旧版 `scripts/factor_ic.py` 只输出日度 Spearman IC 的均值与 `IC>0` 占比。
三个后果：

1. **无法区分「有效」与「样本太少」**：一个只在 15% 候选上有值的因子，
   和一个全样本有值的因子，IC 均值可以直接比较，但置信度完全不同；
2. **重叠标签导致 t 值虚高**：标签是 T+1→T+3 收益，相邻三天的 IC 天然相关，
   普通 `t = mean/(std/√n)` 会高估显著性；
3. **线性单调 ≠ 可交易**：IC 只衡量秩相关，不告诉你「最高分位是否真的跑赢
   最低分位」。若两端都有正超额（U 型），Top1 选股仍可能无效。

因此本模块固定输出六件事：覆盖度、IC 均值/ICIR、Newey-West t、分位价差、
分位单调性、分折稳定性；批量评估时再叠加 Benjamini-Hochberg FDR，
控制「一次体检几十个因子」带来的多重检验假阳性。

边界：本模块**只做统计描述**，不生成交易信号，也不判断「能不能上线」。
"""
from __future__ import annotations

import math
import statistics
from typing import Iterable, Mapping, Sequence

from scipy.stats import spearmanr


def _finite(v) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def _pairs(rows: Sequence[dict], feature: str, label: str) -> tuple[list[float], list[float]]:
    xs, ys = [], []
    for r in rows:
        x, y = _finite(r.get(feature)), _finite(r.get(label))
        if x == x and y == y:
            xs.append(x)
            ys.append(y)
    return xs, ys


def daily_ic(rows_by_day: Mapping[int, list[dict]], days: Sequence[str], feature: str,
             label: str = "excess", min_n: int = 5) -> list[tuple[str, float]]:
    """逐日横截面 Spearman IC；样本不足或因子无区分度时跳过该日。"""
    out: list[tuple[str, float]] = []
    for k, rows in rows_by_day.items():
        if len(rows) < min_n:
            continue
        xs, ys = _pairs(rows, feature, label)
        if len(xs) < min_n or len(set(xs)) < 2:
            continue
        c = spearmanr(xs, ys).correlation
        if c is not None and math.isfinite(c):
            out.append((days[k], float(c)))
    return out


def coverage(rows_by_day: Mapping[int, list[dict]], feature: str,
             label: str = "excess") -> dict:
    """因子在「有标签样本」上的非空占比。低于 0.5 的因子不应参与横截面排序。"""
    total = valid = 0
    for rows in rows_by_day.values():
        for r in rows:
            y = _finite(r.get(label))
            if y != y:
                continue
            total += 1
            x = _finite(r.get(feature))
            valid += int(x == x)
    return {"n": valid, "total": total, "ratio": round(valid / total, 4) if total else 0.0}


def newey_west_t(values: Sequence[float], lags: int = 5) -> float | None:
    """均值是否显著不为 0，按 Newey-West 调整重叠标签的自相关。

    重叠 h 期标签的 IC 序列通常有 h-1 阶自相关；`lags` 默认 5 已覆盖 T+3 场景。
    样本不足 10 或方差为 0 时返回 None，不用 0 冒充「不显著」。
    """
    n = len(values)
    if n < 10:
        return None
    mean = statistics.fmean(values)
    e = [v - mean for v in values]
    gamma0 = sum(x * x for x in e) / n
    var = gamma0
    use_lags = min(lags, max(0, n // 4))
    for lag in range(1, use_lags + 1):
        gamma = sum(e[i] * e[i - lag] for i in range(lag, n)) / n
        var += 2 * (1 - lag / (use_lags + 1)) * gamma
    if var <= 0:
        return None
    return mean / math.sqrt(var / n)


def _p_value(t: float | None, n: int) -> float | None:
    if t is None or n < 2:
        return None
    return math.erfc(abs(t) / math.sqrt(2))


def summarize_ic(values: Sequence[float], lags: int = 5) -> dict:
    """IC 序列 → 均值、标准差、ICIR、普通 t、NW-t、p、正向占比。"""
    n = len(values)
    if not n:
        return {"n": 0, "mean": None, "std": None, "ir": None,
                "t": None, "t_nw": None, "p_nw": None, "pos_ratio": None}
    mean = statistics.fmean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    t = mean / (sd / math.sqrt(n)) if sd else None
    t_nw = newey_west_t(values, lags=lags)
    return {
        "n": n,
        "mean": round(mean, 4),
        "std": round(sd, 4),
        "ir": round(mean / sd, 3) if sd else None,
        "t": round(t, 2) if t is not None else None,
        "t_nw": round(t_nw, 2) if t_nw is not None else None,
        "p_nw": round(_p_value(t_nw, n), 4) if t_nw is not None else None,
        "pos_ratio": round(100 * sum(1 for v in values if v > 0) / n, 1),
    }


def _bucket_means(xs: Sequence[float], ys: Sequence[float], q: int) -> list[float] | None:
    order = sorted(range(len(xs)), key=lambda i: (xs[i], i))
    groups: list[list[int]] = [[] for _ in range(q)]
    for pos, i in enumerate(order):
        groups[min(pos * q // len(order), q - 1)].append(i)
    if any(not g for g in groups):
        return None
    return [statistics.fmean(ys[i] for i in g) for g in groups]


def quantile_profile(rows_by_day: Mapping[int, list[dict]], feature: str,
                     label: str = "excess", q: int = 5, min_n: int = 10) -> dict:
    """按因子值分 q 组，看各组的平均标签；`spread = 最高组 − 最低组`。

    这是「因子能不能用于 Top1」的直接证据：IC 显著但分位价差为负，
    说明高分位反而更差，不能仅凭 IC 符号选股。
    """
    per_day: list[list[float]] = []
    for rows in rows_by_day.values():
        if len(rows) < max(min_n, q * 2):
            continue
        xs, ys = _pairs(rows, feature, label)
        if len(xs) < max(min_n, q * 2):
            continue
        means = _bucket_means(xs, ys, q)
        if means:
            per_day.append(means)
    if not per_day:
        return {"q": q, "means": None, "spread": None, "monotonic": None, "days": 0}
    means = [round(statistics.fmean(day[i] for day in per_day), 4) for i in range(q)]
    idx = list(range(q))
    rho = spearmanr(idx, means).correlation if len(set(means)) > 1 else None
    return {
        "q": q,
        "means": means,
        "spread": round(means[-1] - means[0], 4),
        "monotonic": round(float(rho), 3) if rho is not None and math.isfinite(rho) else None,
        "days": len(per_day),
    }


def ic_decay(rows_by_day: Mapping[int, list[dict]], days: Sequence[str], feature: str,
             horizons: Sequence[int] = (2, 3, 5, 10), min_n: int = 5,
             lags: int = 5) -> dict:
    """IC 衰减：同一因子在 T+2 / T+3 / T+5 / T+10 开盘标签上的预测力。

    读法：若 IC 只在前 1–2 日有效、第 3 日已接近 0，说明它适合短持有；
    若衰减很慢，才支持更长持有期。**半衰期**定义为 |IC| 首次降到
    「首周期 |IC| 的一半」以下的周期；未命中则为 None。

    前提：`_build_rows(..., horizons=...)` 已生成 `excess_<h>` 标签。
    缺失标签按 NaN 处理，不会被当成 0。
    """
    path: dict[str, dict] = {}
    for h in horizons:
        series = daily_ic(rows_by_day, days, feature, label=f"excess_{h}", min_n=min_n)
        path[str(h)] = summarize_ic([c for _, c in series], lags=lags)

    def _abs(h: int) -> float | None:
        v = path.get(str(h), {}).get("mean")
        return abs(v) if v is not None else None

    means = {h: path.get(str(h), {}).get("mean") for h in horizons}
    half_life = _half_life(means, horizons)
    first = means.get(horizons[0]) if horizons else None
    last = means.get(horizons[-1]) if horizons else None
    ratio = round(last / first, 3) if (first not in (None, 0) and last is not None) else None
    return {
        "horizons": list(horizons),
        "ic": path,
        "half_life": half_life,
        "decay_ratio": ratio,
    }


def _half_life(means: Mapping[int, float | None],
               horizons: Sequence[int]) -> int | None:
    """|IC| 首次降到首周期一半以下的周期；首周期缺失或为 0 时返回 None。"""
    if not horizons:
        return None
    base = means.get(horizons[0])
    if base is None or base == 0:
        return None
    base = abs(base)
    for h in horizons[1:]:
        cur = means.get(h)
        if cur is not None and abs(cur) <= base / 2:
            return h
    return None


def normalize_folds(folds: Iterable) -> list[tuple[str, str, str]]:
    """兼容 `(name, train_end, test_start, test_end)` 与 `(name, start, end)`。"""
    out = []
    for f in folds:
        if len(f) == 4:
            out.append((str(f[0]), str(f[2]), str(f[3])))
        elif len(f) == 3:
            out.append((str(f[0]), str(f[1]), str(f[2])))
        else:
            raise ValueError(f"折定义必须是 3 或 4 元组：{f}")
    return out


def cross_sectional_variation(rows_by_day: Mapping[int, list[dict]], feature: str,
                              label: str = "excess", min_n: int = 5) -> dict:
    """因子在横截面上是否有差异。

    `idx_pct` / `regime_*` / `breadth` / `lu_ratio` 这类**市场状态变量**，
    同一天对所有股票取值相同。它们的 IC 在数学上无定义（分母秩方差为 0），
    旧版会把它归为「无样本」，与「数据缺失」混为一谈。
    """
    days_total = constant_days = 0
    for rows in rows_by_day.values():
        xs, _ = _pairs(rows, feature, label)
        if len(xs) < min_n:
            continue
        days_total += 1
        if len(set(xs)) < 2:
            constant_days += 1
    return {
        "days": days_total,
        "constant_days": constant_days,
        "constant_ratio": round(constant_days / days_total, 3) if days_total else 0.0,
    }


def evaluate(rows_by_day: Mapping[int, list[dict]], days: Sequence[str], feature: str,
             label: str = "excess", folds: Iterable | None = None,
             min_n: int = 5, q: int = 5, lags: int = 5) -> dict:
    """单因子体检。`folds` 为 None 时只出全样本结果。"""
    series = daily_ic(rows_by_day, days, feature, label=label, min_n=min_n)
    values = [c for _, c in series]
    variation = cross_sectional_variation(rows_by_day, feature, label=label, min_n=min_n)
    rec = {
        "factor": feature,
        "coverage": coverage(rows_by_day, feature, label=label),
        "variation": variation,
        "ic": summarize_ic(values, lags=lags),
        "quantile": quantile_profile(rows_by_day, feature, label=label, q=q),
        "folds": {},
    }
    for name, start, end in normalize_folds(folds or ()):
        seg = [c for d, c in series if start <= d <= end]
        rec["folds"][name] = summarize_ic(seg, lags=lags)
    rec["strength"] = _strength(rec["ic"], variation)
    return rec


def _strength(ic: Mapping, variation: Mapping | None = None) -> str:
    """仅描述统计强度，不构成「可交易」结论。"""
    var = variation or {}
    if var.get("days") and var.get("constant_ratio") == 1.0:
        return "无横截面差异"
    if not ic.get("n"):
        return "无样本"
    mean, t = abs(ic.get("mean") or 0), abs(ic.get("t_nw") or 0)
    if mean >= 0.03 and t >= 2.0:
        return "显著"
    if mean >= 0.02 and t >= 1.5:
        return "边际"
    return "不显著"


def benjamini_hochberg(pvals: Sequence[float | None]) -> list[float | None]:
    """BH-FDR：返回 q 值，长度与输入一致；None 原样保留。"""
    idx = [i for i, p in enumerate(pvals) if p is not None]
    m = len(idx)
    out: list[float | None] = [None] * len(pvals)
    if not m:
        return out
    ordered = sorted(idx, key=lambda i: pvals[i])
    prev = 1.0
    for rank in range(m, 0, -1):
        i = ordered[rank - 1]
        q = min(prev, pvals[i] * m / rank)
        out[i] = round(q, 4)
        prev = q
    return out
