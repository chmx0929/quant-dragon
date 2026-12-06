#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 卖点判定 —— **唯一实现**。回测内核 / `exit_v7`（收盘权威）/ `check_sell_v7`（盘中）共用。

为什么要有这个模块
------------------
2026-12-04 审计发现：同一套卖点规则在三个地方各写一遍，阈值虽然被 selftest 锁住了，
但**输入口径与优先级锁不住**，于是出现了三处真实分叉：

  1. 情绪抑制：`exit_v7` 用 lag-1 日频分，`check_sell_v7` 用盘中实时分
     ⇒ 同一天可能一个说「卖」一个说「持有」；
  2. MA7 有效性：`exit_v7` 要求前 7 日**全有**收盘（`.all()`），内核用 `nanmean`
     ⇒ 停牌复牌股可能一边判破位、一边不判；
  3. 大盘比较符：`exit_v7` 用 `>`，内核用 `>=` ⇒ 恰好相等时结论相反。

本模块把规则、优先级、边界收成一处：**输入是纯数据（ExitState），输出是动作 + 原因**，
不做任何 IO，因此可被三处调用，也可被单测直接覆盖。

规则（与 `docs/V7_STRATEGY.md` 一致）
-----------------------------------
1. 大盘（上证）收盘 **< MA7** ⇒ 全部清仓（最高优先级，short-circuit，**不受情绪抑制影响**）
1.5 灾难止损：浮亏 ≤ `-stop_loss_pct` ⇒ 卖出（**不受情绪抑制影响**）。
   ⚠ 2026-12-06 审计补：此前本模块**没有任何止损分支**，`ExitState.entry` 字段存在但从未被读；
   而 `check_sell_v7.py` 在模块外自己叠加了一段止损 ⇒ 收盘权威路径（`exit_v7`）与盘中路径
   对「止损」的行为不一致：设了 `EXEC_STOP_LOSS>0` 时只有盘中会卖，收盘判定仍说「持有」。
   现收到本模块，三处（回测 / exit_v7 / check_sell_v7）共用。
   ⚠ 灾难止损与「情绪 > SENT_HOLD_MAX 暂缓卖出」冲突时，**止损优先**：情绪抑制的语义是
   「强势日不因常规卖点下车」，不适用于灾难保护。回测内核已同步（`_sl_hit` 在情绪抑制之后重置）。
2. 个股收盘 < 个股 MA7
3. 个股放量下跌：跌 且 成交额 > `EXIT_DUMP_VOL_MULT` × 前 5 日均额
4. 板块连续走弱 ≥ `EXIT_SEC_WEAK_DAYS` 个交易日（连续不在板块 MA7 之上）
5. 板块放量下跌：板块跌 且 成交额 > `EXIT_DUMP_VOL_MULT` × 前 5 日均额
6. 板块单日跌幅 < `EXIT_SEC_DROP_PCT`（%）
7. 情绪抑制：滞后 `SENT_LAG` 天的温度分 > `SENT_HOLD_MAX` ⇒ 规则 2~6 **暂缓**
   （`SENT_HOLD_MAX < 0` 时关闭；情绪分缺失时**不抑制**，宁可卖）
   ★ 2026-12-06 审计（D1）：抑制必须同时满足 **`market_ok is True`（大盘明确站上）**。
     指数不可用（`market_ok=None`，数据缺口）时同样**不抑制 → 照卖**（宁可卖，不赌）；
     回测内核已同步加上 `_idx_known` 前提（此前内核不看这个条件 ⇒ 缺口日回测抑制、实盘不抑制）。

口径约定（全部在此固定，调用方不得各自解释）
------------------------------------------
· `sec_ret` 是**小数**（−4.26% = −0.0426），规则 6 内部 ×100 与百分比阈值比较；
· 个股 MA7 必须由 `MIN_MA_VALID` 个有效收盘算出，不足则视为「不可判定」，不触发规则 2；
· 大盘比较用 `>=`（等于 MA7 视为站上）；
· T+1 由调用方在外层处理（本模块不判）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from config import v7 as V7

SELL, HOLD = "sell", "hold"


@dataclass
class ExitState:
    """一次卖点判定所需的全部输入。缺值用 None / float('nan') 表示。"""
    code: str = ""
    sector: str = ""
    close: float | None = None
    pct: float | None = None           # 当日涨跌幅（%）
    ma7: float | None = None           # 个股 MA7（前 N 日收盘均值）
    ma_valid: int = 0                  # 前 N 日**有效收盘**个数
    entry: float | None = None
    amt: float | None = None           # 当日成交额（元）
    vma5: float | None = None          # 前 5 日均额（元）
    sec_ret: float | None = None       # 板块当日涨跌幅（**小数**）
    sec_weak: int = 0                  # 板块连续不在 MA7 之上天数
    sec_dump: bool = False             # 板块放量下跌
    market_ok: bool | None = None      # True=站上 MA7；False=跌破；None=不可用
    market_close: float | None = None
    market_ma7: float | None = None
    sent_score: int | None = None      # 滞后 SENT_LAG 天的温度分
    stop_loss_pct: float = 0.0         # 灾难止损阈值（%）；0=不设。2026-12-06 补
    meta: dict = field(default_factory=dict)


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def _finite(x) -> bool:
    return x is not None and _f(x) == _f(x)


def decide(st: ExitState) -> dict:
    """返回 {"action", "rule", "reasons", "suppressed"}。

    rule ∈ {market_break, stock_break, stock_dump, sector_weak, sector_dump,
            sector_drop, sentiment_hold, none}
    """
    vol_mult = V7.EXIT_DUMP_VOL_MULT
    weak_days = V7.EXIT_SEC_WEAK_DAYS
    drop_pct = V7.EXIT_SEC_DROP_PCT
    ma_valid_need = int(getattr(V7, "MIN_MA_VALID", 7))

    # ---- 1) 大盘破 MA7：全清，且不受情绪抑制 ----
    if st.market_ok is False:
        return {"action": SELL, "rule": "market_break",
                "reasons": [f"大盘破 MA7（上证 {st.market_close:.2f} < MA7 {st.market_ma7:.2f}）→ 全部清仓"],
                "suppressed": []}

    # ---- 1.5) 灾难止损：不受情绪抑制（灾难保护优先于「强势日不下车」）----
    #   ★ 2026-12-06 审计补：本模块此前无止损分支，导致 exit_v7（收盘权威）永不止损。
    _sl = float(st.stop_loss_pct or 0.0)
    if _sl > 0 and _finite(st.close) and _finite(st.entry) and _f(st.entry) > 0:
        _pnl = (_f(st.close) / _f(st.entry) - 1) * 100
        if _pnl <= -_sl:
            return {"action": SELL, "rule": "stop_loss",
                    "reasons": [f"灾难止损：浮亏 {_pnl:.2f}% ≤ −{_sl:.0f}%（成本 {_f(st.entry):.2f}）"],
                    "suppressed": []}

    trig: list[tuple[str, str]] = []

    # ---- 2) 个股破 MA7（要求 MA7 由足够的有效收盘算出）----
    if (_finite(st.close) and _finite(st.ma7) and st.ma_valid >= ma_valid_need
            and _f(st.close) < _f(st.ma7)):
        trig.append(("stock_break", f"个股收盘 {_f(st.close):.2f} < MA7 {_f(st.ma7):.2f}"))

    # ---- 3) 个股放量下跌 ----
    if (_finite(st.pct) and _finite(st.amt) and _finite(st.vma5)
            and _f(st.pct) < 0 and _f(st.vma5) > 0 and _f(st.amt) > vol_mult * _f(st.vma5)):
        trig.append(("stock_dump",
                     f"个股放量下跌：跌 {abs(_f(st.pct)):.2f}%，"
                     f"成交额 {_f(st.amt) / max(_f(st.vma5), 1e-9):.1f}× 前 5 日均额"))

    # ---- 4~6) 板块 ----
    if st.sec_weak >= weak_days:
        trig.append(("sector_weak", f"板块「{st.sector}」连续 {st.sec_weak} 日走弱（跌出 MA7）"))
    if st.sec_dump:
        trig.append(("sector_dump", f"板块「{st.sector}」放量下跌"))
    if _finite(st.sec_ret) and _f(st.sec_ret) * 100 < drop_pct:
        trig.append(("sector_drop",
                     f"板块「{st.sector}」单日跌 {_f(st.sec_ret) * 100:.2f}%（< {drop_pct}%）"))

    if not trig:
        return {"action": HOLD, "rule": "none", "reasons": [], "suppressed": []}

    # ---- 7) 情绪抑制：只抑制个股/板块，不抑制大盘（上面已 short-circuit）----
    #   `market_ok is True` 是刻意的：只有「大盘明确站上」才允许用「强势日不下车」豁免；
    #   大盘未知（None，指数数据缺失）= 不豁免 ⇒ 照卖（宁可卖，不赌）。见模块 docstring 第 7 条。
    hold_max = V7.SENT_HOLD_MAX
    suppressed: list[str] = []
    if (st.market_ok is True and hold_max >= 0 and st.sent_score is not None
            and int(st.sent_score) > int(hold_max)):
        suppressed = [msg for _, msg in trig]
        return {"action": HOLD, "rule": "sentiment_hold",
                "reasons": [f"情绪温度分 {st.sent_score} > {hold_max}"
                            f"（lag={V7.SENT_LAG}）⇒ **暂缓卖出**（强势日不因卖点下车）",
                            "本次本会触发（明日再看）：" + "；".join(suppressed)],
                "suppressed": suppressed}

    return {"action": SELL, "rule": trig[0][0], "reasons": [m for _, m in trig], "suppressed": []}
