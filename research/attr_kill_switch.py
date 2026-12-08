#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 kill-switch 候选规则评估（笔级，基于官方基准逐笔）。

问题
----
P01 没有成文 kill-switch，而它的 2025 / 2026 都参与过选参 ⇒ **没有真正的样本外**。
「什么时候该停手复审」是唯一能用纯风控手段补上的缺口。

本脚本回答三件事，而不是直接给一条规则：
1. 各候选阈值在基准 156 笔序列上会被**触发几次**、发生在哪些年份；
2. **触发之后那一段行情到底是好还是坏** —— 这是决定 kill-switch 是保护还是自毁的关键；
3. 剔除「冷却窗内交易」后的累计收益变化（**下界近似**，见下）。

口径纪律
--------
- 这是**笔级近似**，不是重跑内核。真实 kill-switch 会改变后续买入时点与标的
  （单仓路径依赖，见 MEMORY §6.6：只改 2 个决策点也能差 −906pp）。
  所以本脚本的"剔除后收益"只能回答「被掐掉的那段行情好不好」，**不能当作实施后的收益预测**。
- 冷却长度用**笔数**而非交易日（笔级只能按笔推进）；真实实施须换算成交易日并要求
  与 `EXIT_AT_NEXT_OPEN` 的成交口径一致。敏感性给 3/5/10 笔三档。
- 触发条件是**已实现**口径（只看已平仓交易），不含浮亏 —— 实盘可在收盘后用台账直接算。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "reports/v7_base_latest.json"

# 候选规则：(名字, 阈值, 说明)
RULES = [
    ("dd20_15", ("dd", 20, 15.0), "滚动 20 笔复利净值回撤 ≥ 15%"),
    ("dd20_10", ("dd", 20, 10.0), "滚动 20 笔复利净值回撤 ≥ 10%"),
    ("dd10_15", ("dd", 10, 15.0), "滚动 10 笔复利净值回撤 ≥ 15%"),
    ("lose6", ("lose", 6, 0), "连续亏损 6 笔"),
    ("lose5", ("lose", 5, 0), "连续亏损 5 笔"),
    ("sum10_m10", ("sum", 10, -10.0), "滚动 10 笔累计 ≤ −10%"),
    # 结构性档：从**全期历史峰值**起算的账户回撤。语义是「永久停手/人工复审」，
    # 不是「冷却几笔」——因为账户级回撤不会因为停 10 笔而修复，故不对它做冷却剔除模拟。
    ("ddall_30", ("ddall", 0, 30.0), "账户自历史峰值回撤 ≥ 30%"),
    ("ddall_40", ("ddall", 0, 40.0), "账户自历史峰值回撤 ≥ 40%"),
    ("ddall_50", ("ddall", 0, 50.0), "账户自历史峰值回撤 ≥ 50%"),
]
COOLDOWNS = (3, 5, 10)


def load() -> list[dict]:
    trades = json.loads(BASE.read_text(encoding="utf-8"))["trades"]
    # 防御：基准必须是 156 笔已平仓（与 MEMORY §0 一致），否则口径已漂
    if len(trades) != 156:
        raise ValueError(f"基准笔数 {len(trades)} ≠ 156 ⇒ 基准已变，本脚本结论作废")
    return trades


def cum(trades: list[dict]) -> float:
    return round(100 * (float(np.prod([1.0 + t["ret"] / 100.0 for t in trades])) - 1.0), 2)


def maxdd(rets: np.ndarray) -> float:
    nav = np.cumprod(1.0 + rets)
    peak = np.maximum.accumulate(nav)
    return round(100 * float(np.max((peak - nav) / peak)), 2) if len(nav) else 0.0


def triggers(rets: np.ndarray, kind: str, window: int, thr: float) -> list[int]:
    """返回触发索引（该笔平仓之后即刻触发）。索引 i 表示「第 i 笔平仓后」进入冷却。"""
    out: list[int] = []
    for i in range(len(rets)):
        if kind == "lose":
            lo = max(0, i - window + 1)
            seg = rets[lo:i + 1]
            if len(seg) == window and (seg <= 0).all():
                out.append(i)
        elif kind == "sum":
            lo = max(0, i - window + 1)
            seg = rets[lo:i + 1]
            if len(seg) == window and (float(np.prod(1.0 + seg)) - 1.0) * 100 <= thr:
                out.append(i)
        elif kind == "dd":
            lo = max(0, i - window + 1)
            seg = rets[lo:i + 1]
            if len(seg) < window:
                continue
            nav = np.cumprod(1.0 + seg)
            peak = np.maximum.accumulate(nav)
            dd = float(np.max((peak - nav) / peak)) * 100
            if dd >= thr:
                out.append(i)
        elif kind == "ddall":
            nav = np.cumprod(1.0 + rets[:i + 1])
            peak = np.maximum.accumulate(nav)
            dd = float((1.0 - nav[-1] / peak[-1]) * 100)
            prev = 0.0
            if i > 0:
                navp = np.cumprod(1.0 + rets[:i])
                peakp = np.maximum.accumulate(navp)
                prev = float((1.0 - navp[-1] / peakp[-1]) * 100)
            # 去抖：只在**首次进入**该档时记一次（连续满足不重复计）
            if dd >= thr > prev:
                out.append(i)
    return out


def apply_cooldown(hits: list[int], n: int, cool: int) -> set[int]:
    """冷却窗内被跳过的交易索引（笔级）。

    触发点 i 之后紧接的 cool 笔（i+1 .. i+cool）视作"停手"。
    ⚠ 真实情形下停手会推迟买入，从而买到**别的**票；本函数只做"跳过"，是极简近似。
    """
    skip: set[int] = set()
    last = -1
    for i in hits:
        if i <= last:          # 上一次冷却尚未结束，合并
            continue
        for k in range(i + 1, min(n, i + 1 + cool)):
            skip.add(k)
        last = i + cool
    return skip


def main() -> int:
    trades = load()
    rets = np.array([t["ret"] / 100.0 for t in trades], dtype=float)
    n = len(trades)
    base_cum, base_dd = cum(trades), maxdd(rets)
    print(f"基准：{n} 笔 / 毛累计 {base_cum:+.2f}% / 已实现毛回撤 {base_dd:.2f}% / "
          f"毛胜率 {100 * (rets > 0).mean():.2f}%（笔级毛口径；净口径需另行扣费）\n", flush=True)

    rows = []
    for name, (kind, w, thr), desc in RULES:
        hits = triggers(rets, kind, w, thr)
        if not hits:
            print(f"- {name:<10} {desc:<28} 全期 **0 次触发** ⇒ 对历史无约束力", flush=True)
            rows.append(dict(rule=name, desc=desc, hits=0))
            continue
        # 触发后的跟随窗口：那一段到底赚不赚
        follows = []
        for i in hits:
            seg = rets[i + 1:i + 11]
            if len(seg):
                follows.append((float(np.prod(1.0 + seg) - 1.0) * 100, len(seg)))
        f_mean = round(float(np.mean([f for f, _ in follows])), 2)
        f_med = round(float(np.median([f for f, _ in follows])), 2)
        years = sorted({str(trades[i]["x"])[:4] for i in hits})
        print(f"- {name:<10} {desc:<28} 触发 **{len(hits)}** 次 / 年份 {','.join(years)}", flush=True)
        print(f"  {'':<10} 触发后 10 笔的净值变化：均值 {f_mean:+.2f}% / 中位 {f_med:+.2f}%"
              f"（{'⚠ 触发后仍在涨 ⇒ 停手会砍掉盈利段' if f_mean > 0 else '触发后确实下跌 ⇒ 停手有价值'}）", flush=True)
        sub = dict(rule=name, desc=desc, hits=len(hits), years=years,
                   follow_mean=f_mean, follow_median=f_med)
        if kind == "ddall":
            print(f"  {'':<10} 结构性档：语义为「永久停手 + 人工复审」，不做冷却剔除模拟"
                  f"（账户级回撤不会因停几笔而修复）", flush=True)
            rows.append(sub)
            print(flush=True)
            continue
        for cool in COOLDOWNS:
            skip = apply_cooldown(hits, n, cool)
            kept = [t for i, t in enumerate(trades) if i not in skip]
            p = cum(kept)
            d = maxdd(np.array([t["ret"] / 100.0 for t in kept], dtype=float))
            sub[f"cool{cool}"] = dict(skipped=len(skip), n=len(kept), cum=p,
                                      d_cum=round(p - base_cum, 2), dd=d,
                                      d_dd=round(d - base_dd, 2))
            print(f"  {'':<10} 冷却 {cool:>2} 笔 ⇒ 跳过 {len(skip):>2} 笔 / 累计 {p:>+10.2f}% "
                  f"({p - base_cum:>+9.2f}pp) / 回撤 {d:>5.2f}% ({d - base_dd:>+5.2f}pp)", flush=True)
        rows.append(sub)
        print(flush=True)

    payload = dict(base=dict(n=n, cum=base_cum, dd=base_dd), rules=rows,
                   note="笔级近似；real kill-switch 路径依赖，累计差额不可作为实施后收益预测")
    path = ROOT / "reports/kill_switch_eval.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[产物] {path.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
