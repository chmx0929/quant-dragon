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
2. 个股收盘严格低于此前 STOCK_EXIT_MA 个交易日的平均收盘。旧 MA7 可独立开启。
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
· 替代均线使用此前固定交易日窗口中的有限收盘，至少一根有效；旧 MA7 单独要求 MIN_MA_VALID 根。
· 大盘比较用 `>=`（等于 MA7 视为站上）；
· T+1 由调用方在外层处理（本模块不判）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

import numpy as np

from config import v7 as V7

SELL, HOLD = "sell", "hold"

# ★ 2026-12-08 审计（D2′）：`DISABLE_SELL_RULES` 曾有两类静默失败 ——
#   ① 名字拼错（如 `sector_drop pct` / `max_hold_days`）被静默忽略，以为关了其实没关；
#   ② `trail_give` / `max_hold` 在过滤**之后**才 append，所以写进 DISABLE 也不起作用。
#   现在：未知名直接抛错（fail-closed，宁可实盘早报错也不要静默少灭一条卖点），
#   且 trail_give / max_hold 也受 DISABLE 控制（研究做消融时才真的能关）。
KNOWN_SELL_RULES: frozenset[str] = frozenset({
    "market_break", "stock_break", "stock_dump",
    "sector_weak", "sector_dump", "sector_drop",
    "stock_lost_bull", "sector_lost_bull",
    "trail_give", "max_hold",
})


def parse_disable_rules(raw) -> set[str]:
    """把 `DISABLE_SELL_RULES` 解析成集合，并拒绝未知规则名。"""
    rules = {r.strip() for r in str(raw or "").split(",") if r.strip()}
    unknown = rules - KNOWN_SELL_RULES
    if unknown:
        raise ValueError(
            f"DISABLE_SELL_RULES 含未知卖点名 {sorted(unknown)}；"
            f"可用名：{sorted(KNOWN_SELL_RULES)}（拼错会被静默忽略 ⇒ 以为关了其实没关）")
    return rules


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
    stock_exit_ma: float | None = None
    stock_exit_ma_period: int = V7.STOCK_EXIT_MA
    stock_exit_ma_valid: int = -1     # 前 N 日**有效收盘**个数；-1=调用方未提供（不额外限制）
    # ===== P01 新增：趋势失守与持仓风控 =====
    stock_trend_lost: bool = False      # 个股昨日严格多头、今日不再严格多头（含当日收盘）
    sector_trend_lost: bool = False     # 板块同上
    peak_drawdown_pct: float | None = None  # 持仓期最高收盘回撤（%，负数）
    hold_days: int | None = None        # 买入日收盘=0 的交易日数


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def _finite(x) -> bool:
    return isfinite(_f(x))


def quote_price(quote, field="close") -> float:
    """个股实际报价。缺行情、停牌或无有效价格时不可判断个股均线。"""
    if not quote or quote.get("is_suspended") or quote.get("trade_status") in ("停牌", "暂停交易"):
        return float("nan")
    px = _f(quote.get(field))
    return px if isfinite(px) and px > 0 else float("nan")


def alignment_state(closes, periods):
    """严格多头/空头状态；窗口含最新收盘且要求每日有效。None=数据不足。"""
    if not periods:
        return None
    need = max(int(x) for x in periods)
    values = np.asarray(closes, dtype=float)
    if len(values) < need:
        return None
    seg = values[-need:]
    if not np.all(np.isfinite(seg) & (seg > 0)):
        return None
    means = [float(seg[-int(p):].mean()) for p in periods]
    if all(means[k] > means[k + 1] for k in range(len(means) - 1)):
        return "bull"
    if all(means[k] < means[k + 1] for k in range(len(means) - 1)):
        return "bear"
    return "other"


def lost_bull(closes, periods):
    """昨日严格多头、今日不再严格多头；今日数据不完整则不触发。"""
    values = np.asarray(closes, dtype=float)
    need = max(int(x) for x in periods)
    if len(values) < need + 1:
        return False
    current = alignment_state(values, periods)
    if current is None:
        return False
    prev = alignment_state(values[:-1], periods)
    return bool(prev == "bull" and current != "bull")


def prior_stock_ma(prior_closes, period):
    """固定交易日窗口，不含判定日，不向前补足缺失收盘。"""
    if period <= 0 or len(prior_closes) < period:
        return None
    values = np.asarray(prior_closes[-period:], dtype=float)
    valid = np.isfinite(values) & (values > 0)
    return float(np.nanmean(np.where(valid, values, np.nan))) if valid.any() else None


def regular_triggers(st: ExitState, *, vol_mult: float, weak_days: int, drop_pct: float,
                     ma_valid_need: int) -> list[tuple[str, str]]:
    """收盘与回测共用的个股、板块五条规则，按展示优先级返回命中清单。"""
    trig: list[tuple[str, str]] = []

    # ---- 2) 个股破均线：现行 STOCK_EXIT_MA=5（此前固定窗口的有限收盘均值）；
    #      旧 MA7 规则保留为可独立开启的兼容分支（要求 MIN_MA_VALID 根有效收盘）。----
    if (_finite(st.close) and _finite(st.ma7) and st.ma_valid >= ma_valid_need
            and _f(st.close) < _f(st.ma7)):
        trig.append(("stock_break", f"个股收盘 {_f(st.close):.2f} < MA7 {_f(st.ma7):.2f}"))
    # ★ 2026-12-08 审计（D1′）：`prior_stock_ma` 用 nanmean，只要求窗口长度够、不要求每根有效
    #   ⇒ 长期停牌股可能用 1 根收盘就构成「MA5」，复牌首日一跌就被判「跌破 MA5」。
    #   实测现行基准 156 笔里 **0 笔**处于该退化情形（前 5 日有效收盘全部为 5 根），
    #   所以这道门槛对基准是 0 笔影响；它只防未来的停牌复牌样本。
    _ma5_valid_ok = (st.stock_exit_ma_valid < 0
                     or st.stock_exit_ma_valid >= min(3, max(1, int(st.stock_exit_ma_period))))
    if (st.stock_exit_ma_period > 0 and st.stock_exit_ma_period != 7
            and _ma5_valid_ok
            and _finite(st.close) and _finite(st.stock_exit_ma) and _f(st.close) < _f(st.stock_exit_ma)):
        trig.append((f"stock_break_ma{st.stock_exit_ma_period}",
                     f"个股收盘 {_f(st.close):.2f} < MA{st.stock_exit_ma_period} {_f(st.stock_exit_ma):.2f}"))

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

    # ---- P01：趋势失守（个股/板块） ----
    if getattr(V7, "EXIT_STOCK_TREND_MA", ()) and st.stock_trend_lost:
        trig.append(("stock_lost_bull",
                     f"个股失守 MA{getattr(V7, 'EXIT_STOCK_TREND_MA', ())} 严格多头排列"))
    if getattr(V7, "EXIT_SECTOR_TREND_MA", ()) and st.sector_trend_lost:
        trig.append(("sector_lost_bull",
                     f"板块「{st.sector}」失守 MA{getattr(V7, 'EXIT_SECTOR_TREND_MA', ())} 严格多头排列"))
    return trig


def decide(st: ExitState) -> dict:
    """返回 {"action", "rule", "reasons", "suppressed"}。

    rule ∈ {market_break, stock_break, stock_break_ma{N}, stock_dump, sector_weak,
            sector_dump, sector_drop, stock_lost_bull, sector_lost_bull,
            trail_give, max_hold, stop_loss, sentiment_hold, none}
    """
    vol_mult = V7.EXIT_DUMP_VOL_MULT
    weak_days = V7.EXIT_SEC_WEAK_DAYS
    drop_pct = V7.EXIT_SEC_DROP_PCT
    ma_valid_need = int(getattr(V7, "MIN_MA_VALID", 7))

    trig = regular_triggers(st, vol_mult=vol_mult, weak_days=weak_days, drop_pct=drop_pct,
                            ma_valid_need=ma_valid_need)
    disabled = parse_disable_rules(V7.DISABLE_SELL_RULES)
    # ★ 2026-12-07 审查（B1）：若把 STOCK_EXIT_MA 改回 7（回退用 MA7），而 config 仍禁用
    #   `stock_break`，则**没有任何个股均线卖点**（替代规则只在 period != 7 时生成）。
    #   这里显式恢复，避免「参数回退 = 静默删掉一条核心卖点」。回测内核已同步。
    if int(getattr(V7, "STOCK_EXIT_MA", 7)) == 7 and "stock_break" in disabled:
        disabled.discard("stock_break")
    trig = [(rule, reason) for rule, reason in trig if rule not in disabled]
    sl = float(st.stop_loss_pct or 0.0)
    stop = (sl > 0 and _finite(st.close) and _finite(st.entry) and _f(st.entry) > 0
            and _f(st.close) <= _f(st.entry) * (1 - sl / 100))
    # P01 持仓风控：最高收盘回撤 / 最长持有（与趋势卖点同属常规卖点，受情绪抑制）
    trail = float(getattr(V7, "P01_TRAIL_GIVE_PCT", 0.0) or 0.0)
    if (trail > 0 and "trail_give" not in disabled
            and _finite(st.peak_drawdown_pct) and _f(st.peak_drawdown_pct) <= -trail):
        trig.append(("trail_give",
                     f"持仓最高收盘回撤 {abs(_f(st.peak_drawdown_pct)):.2f}% ≥ {trail:g}%"))
    hold = int(getattr(V7, "P01_MAX_HOLD_DAYS", 0) or 0)
    if hold > 0 and "max_hold" not in disabled and st.hold_days is not None and int(st.hold_days) >= hold:
        trig.append(("max_hold", f"持有满 {hold} 个交易日（买入日收盘=0）"))

    ordinary = [rule for rule, _ in trig]
    if st.market_ok is False and "market_break" not in disabled:
        rules = ["market_break"] + (["stop_loss"] if stop else []) + ordinary
        return {"action": SELL, "rule": "market_break", "exit_rules": rules,
                "reasons": [f"大盘破 MA7（上证 {st.market_close:.2f} < MA7 {st.market_ma7:.2f}）→ 全部清仓"],
                "suppressed": []}
    if stop:
        pnl = (_f(st.close) / _f(st.entry) - 1) * 100
        return {"action": SELL, "rule": "stop_loss", "exit_rules": ["stop_loss"] + ordinary,
                "reasons": [f"灾难止损：浮亏 {pnl:.2f}% ≤ −{sl:.0f}%（成本 {_f(st.entry):.2f}）"],
                "suppressed": []}

    if not trig:
        return {"action": HOLD, "rule": "none", "exit_rules": [], "reasons": [], "suppressed": []}

    # ---- 7) 情绪抑制：只抑制个股/板块，不抑制大盘（上面已 short-circuit）----
    #   `market_ok is True` 是刻意的：只有「大盘明确站上」才允许用「强势日不下车」豁免；
    #   大盘未知（None，指数数据缺失）= 不豁免 ⇒ 照卖（宁可卖，不赌）。见模块 docstring 第 7 条。
    hold_max = V7.SENT_HOLD_MAX
    suppressed: list[str] = []
    if (st.market_ok is True and hold_max >= 0 and st.sent_score is not None
            and int(st.sent_score) > int(hold_max)):
        suppressed = [msg for _, msg in trig]
        return {"action": HOLD, "rule": "sentiment_hold", "exit_rules": [],
                "reasons": [f"情绪温度分 {st.sent_score} > {hold_max}"
                            f"（lag={V7.SENT_LAG}）⇒ **暂缓卖出**（强势日不因卖点下车）",
                            "本次本会触发（明日再看）：" + "；".join(suppressed)],
                "suppressed": suppressed}

    return {"action": SELL, "rule": trig[0][0], "exit_rules": [rule for rule, _ in trig], "reasons": [m for _, m in trig], "suppressed": []}
