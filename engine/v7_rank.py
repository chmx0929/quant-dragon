#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 实盘选股和回测内核共用的候选排序键。元组按字典序取大。

默认 insec 依次比较板块强度（高优先）、个股当日涨幅（低优先）、自板块低点日以来
个股涨幅（高优先）。仅当前面各键相等时比较下一键。计算前已由各入口筛选合格候选。
sector、gain、conc 供研究比较。排序结果不代表实际买入，计划另受持仓、风控和成交约束。
历史复核资料和旧版说明的保留范围见 docs/ARTIFACTS.md。
"""
from __future__ import annotations

# 缺值统一用这个下界，保证「有值永远优于缺值」，且不参与比较时不会抛异常。
MISSING = -9.0

MODES = ("sector", "gain", "conc", "insec")


def _v(x) -> float:
    """把 None / NaN 统一成 MISSING（排序时不允许 NaN 参与比较）。"""
    if x is None:
        return MISSING
    try:
        f = float(x)
    except (TypeError, ValueError):
        return MISSING
    return f if f == f else MISSING          # NaN != NaN


def rank_key(mode: str, *, sector_strength=None, in_sec_pct=None,
             gain_since_low=None, bull_concepts: int = 0) -> tuple:
    """返回**越大越好**的排序键。mode 必须在本模块支持的集合内（fail-closed）。

    参数语义：
      sector_strength 所属板块的强度（口径由 `--sector-rank` 决定：ret5/ret1/trend）
      in_sec_pct      个股当日涨幅（%）—— 只被 `insec` 使用
      gain_since_low  自板块近 250 交易日低点涨幅（小数）
      bull_concepts   所属概念中处于多头排列的个数 —— 只被 `conc` 使用
    """
    m = str(mode or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"未知排序键 mode={mode!r}，只支持 {MODES}")
    g = _v(gain_since_low)
    if m == "gain":
        return (g,)
    if m == "conc":
        return (_v(bull_concepts), g)
    sv = _v(sector_strength)
    if m == "insec":
        # ★ 第二键 = **当日涨幅取负**（越大越好 ⇒ 实际选「涨幅最弱」）。
        #   历史 bug 是实盘把这一键也写成「越大越好」（取最强），与回测相反；
        #   2026-12-05 实测以**最弱**那侧胜出（见模块 docstring 的 93 vs 95 笔对照）。
        #   ★ 2026-12-06 审计修：缺值必须给**下界** `-1e9`，不能给 `MISSING(-9)`。
        #     因为这一键是「-涨幅」，真实值域约 [-21, +21]，`-9` 会**高于**「涨幅 >9%」的票
        #     ⇒ 缺当日涨幅的候选反而排到前面，与「有值永远优于缺值」相反。
        #     （`P` 缺失但 `C`/`ma7` 有效的情形很少，实测基准 0 笔变化。）
        ip = _v(in_sec_pct)
        term = -1e9 if ip == MISSING else -ip
        return (sv, term, g)
    return (sv, g)
