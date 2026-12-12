#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 收盘卖点共用函数。正式判定由 scripts/exit_v7.py 提供输入，交易撮合由调用方负责。

decide() 先收集候选，再按 config.v7.DISABLE_SELL_RULES 和各项开关判定。
常规卖点共六项，任一命中即可形成新卖单。
  · 个股收盘低于此前 5 个交易日中的有效收盘均值。正式路径要求至少 3 个有效收盘。
  · 个股当日下跌且成交额严格大于前 5 日均额的 1.5 倍。
  · 个股 MA5/10/20 或板块 MA5/20/60 从严格多头转为不再严格多头，均线含判定日。
  · 持仓最高收盘回撤至少 5%，或持有满 3 个交易日，买入日收盘算第 0 日。

上证收盘 ≥ MA7 且前一交易日情绪分 > 95 时暂缓新触发的上述六项。指数或情绪缺失时
不暂缓。已经触发的待卖单由调用方保留。T+1 下最早成交时点是下一交易日开盘。
P01 关闭大盘破位、旧个股 MA7、板块连弱、板块放量跌、板块单日大跌及固定止损。
回测内核 topdown_v9 共用 regular_triggers，另按命令行参数处理开关、暂缓和撮合。
sec_ret 用小数，pct 和 peak_drawdown_pct 用百分数。详见 docs/V7_STRATEGY.md。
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
    market_ok: bool | None = None      # True=收盘 ≥ MA7；False=跌破；None=不可用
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
    """按展示顺序收集个股与板块候选，含兼容规则。调用方还需过滤关闭项并判断回撤、期限及暂缓。"""
    trig: list[tuple[str, str]] = []

    # ---- 个股破均线：现行 STOCK_EXIT_MA=5（此前固定窗口的有限收盘均值）；
    #      旧 MA7 规则保留为可独立开启的兼容分支（要求 MIN_MA_VALID 根有效收盘）。----
    if (_finite(st.close) and _finite(st.ma7) and st.ma_valid >= ma_valid_need
            and _f(st.close) < _f(st.ma7)):
        trig.append(("stock_break", f"个股收盘 {_f(st.close):.2f} < MA7 {_f(st.ma7):.2f}"))
    # 只在此前固定窗口内取有效值。正式调用传入有效收盘数，旧接口 -1 表示不额外校验。
    _ma5_valid_ok = (st.stock_exit_ma_valid < 0
                     or st.stock_exit_ma_valid >= min(3, max(1, int(st.stock_exit_ma_period))))
    if (st.stock_exit_ma_period > 0 and st.stock_exit_ma_period != 7
            and _ma5_valid_ok
            and _finite(st.close) and _finite(st.stock_exit_ma) and _f(st.close) < _f(st.stock_exit_ma)):
        trig.append((f"stock_break_ma{st.stock_exit_ma_period}",
                     f"个股收盘 {_f(st.close):.2f} < MA{st.stock_exit_ma_period} {_f(st.stock_exit_ma):.2f}"))

    # ---- 个股放量下跌 ----
    if (_finite(st.pct) and _finite(st.amt) and _finite(st.vma5)
            and _f(st.pct) < 0 and _f(st.vma5) > 0 and _f(st.amt) > vol_mult * _f(st.vma5)):
        trig.append(("stock_dump",
                     f"个股放量下跌：跌 {abs(_f(st.pct)):.2f}%，"
                     f"成交额 {_f(st.amt) / max(_f(st.vma5), 1e-9):.1f}× 前 5 日均额"))

    # 旧板块三条规则仅供兼容，P01 经禁用列表剔除。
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
            and _finite(st.peak_drawdown_pct) and _f(st.peak_drawdown_pct) <= -trail + 1e-12):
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

    # 启用时仅抑制新发生的常规卖点，指数或情绪不可用均不满足暂缓条件。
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
