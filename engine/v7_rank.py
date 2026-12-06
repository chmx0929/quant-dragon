#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 候选排序键 —— **唯一实现**（实盘 `pick_v7` 与回测 `topdown_v9` 共用）。

为什么要有这个模块
------------------
2026-12-05 审计（D2）发现：同一个 `rank=insec` 在两侧**方向相反**——

  · 实盘 `pick_v7.py`：`cands.sort(key=(-sector_5d, -pct, -gain))` 升序
    ⇒ 同板块内取**当日涨幅最强**的那只（与文档「板块内当日涨幅排名」一致）；
  · 回测 `topdown_v9.py`：`_key = (sv, -pct, gain)` 后取 `max()`
    ⇒ 同板块内取 **-pct 最大 = 当日涨幅最弱**的那只。

两处注释都写着「取最强」，但其中一处实现反了。**实测「取最弱」那侧更好**
（2026-12-05，同缓存 `marketx_live.pkl` / end=20261204 / 其余参数全同，只翻第二键方向）：

    取最弱（= 回测原实现，也正是文档那条 +2.2pp/−3.91pp 证据的真实口径）
        93 笔 / 胜率 61.3% / 单笔均值 +4.278% / **中位 +1.549%** / 累计 +3169.07%
    取最强（= 实盘原行为，从未被验证过）
        95 笔 / 胜率 56.8% / 单笔均值 +3.916% / **中位 +0.880%** / 累计 +2289.82%

两者交集 77 笔、各自独有 16/18 笔 ⇒ 不是「1~2 笔路径重排」，是**真的换了选股**。
⚠ 上面的 3169.07% / 2289.82% 是 2026-12-05 旧口径，已作废；「取最弱更优」的方向在现行
  107 笔 / 毛 +1047.82% 基准上仍成立（见 CHANGELOG 164/166）。
分年：2022/2023/2025 取最弱更好、2024 同值、仅 2026 取最强更好（3 好 1 平 1 差）。
机制与本项目其它已验证结论同源：**同板块同日里「涨得最少但仍在上穿 MA7」的那只不是追高**；
取最强 = 在同一板块里再追一层涨幅（对照 `rank=conc` −322pp、`role=leader` −153pp、
概念共振排序 −14.9% 全是「追高就变差」）。

⇒ 按项目纪律「实盘向回测对齐，而不是削回测」（同 `SENT_HOLD_MAX` 那次裁决），
  本模块方向定为**板块内当日涨幅最弱**，`pick_v7` 随之改变，**回测基线与既有文档数字一个都不动**。

本模块把「什么算更好」收成一处：返回一个**越大越好**的元组。
  - 实盘：`sorted(cands, key=..., reverse=True)`
  - 回测：`max(candidates, key=...)`（内核本来就是取最大）
两侧只剩「怎么取到值」的差异，不可能再各写一份方向。

口径（`config.RANK` 的四种取值）
-------------------------------
  sector  = (板块强度, 自板块低点涨幅)                  ← 板块优先
  gain    = (自板块低点涨幅,)                          ← 纯个股弹性
  conc    = (多头排列概念数, 自板块低点涨幅)            ← 已证伪（−322pp），仅研究复现
  insec   = (板块强度, **−当日涨幅**, 自板块低点涨幅)    ← 默认；角色=板块内裁决键

`insec` 是 2026-12-03 的「角色分层」结论：不做「领涨/中位/弹性」这类先验标签，
而是用**同日同板块内的当日涨幅排名**当第二键（方向=取涨幅较小的那只）。
它与「板块强度第一键」不冲突：先选板块，再在板块内选今天涨得更少的那只。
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
