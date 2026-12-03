#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""买卖点计算器 —— 基于量价 + 技术位给出可执行的价位区间。

设计哲学（先读这段，再看代码）
----------------------------
「买入价 / 卖出价」不是一个**预测出来的确定值**。任何人都给不出"这股明天
一定会到 12.34 元"这种结论。本模块给的是**基于技术位的风险预算**：

  买入价 = 在哪个位置进场，风险（到止损位的距离）是可控的
  卖出价 = 在哪个位置止盈，能把浮盈锁住

三条价位来源（互相校验，不依赖单一方法）
--------------------------------------
1. **结构位**：前高/前低、密集成交区、跳空缺口 —— 市场公认的攻防位
2. **均线位**：MA5/MA10/MA20 —— 短线交易的动态支撑压力
3. **波动率位**：ATR（真实波幅）—— 用"几倍 ATR"定义止损，避免被噪声扫掉

★ 关键实证约束（来自 quant.gate.ma_timing 的前瞻回测）
  均线上穿信号 |t| < 0.7，**无统计优势**。因此本模块：
  - 均线只用于**定位支撑压力**，绝不用于"上穿即买"
  - 真正的买点是"回踩支撑不破"或"突破前高放量确认"，而非均线交叉

可下单门槛（2026-09-30 变更）
--------------------------
**旧口径**：要求 (止盈 - 买区中值) / (买区中值 - 止损) >= 2.0。
**已废弃** —— 挂单口径回测（41,520 笔成交）实测胜率随 rr **单调下降**：
rr∈[1.0,1.5) 中位 +2.61%/胜率 52.9%，rr∈[2.0,2.5) 中位 −3.06%/胜率 46.3%，
rr≥3.0 中位 −2.84%/胜率 33.2%。旧闸门拦掉的正是表现最好的那一档（占样本 73%），
导致线上长期输出 0 条推荐。

**新口径**：只判断**风险预算**是否可承受（与收益预测无关）——
止损距离 <= MAX_RISK_PCT，且止盈距离 >= MIN_REWARD_PCT。
rr_ratio 仍计算并输出，但**仅作展示**，不参与筛选。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from config.strategy import (ENTRY_MODE, ENFORCE_STOP_PCT,  # noqa: E402
                             MAX_STOP_PCT)
from datahub.daily_history import load_one  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
LEVEL_DIR = DATA_DIR / "levels"
LEVEL_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class PricePlan:
    """单票的买卖点方案（`levels` 模块的交付结构）。

    字段顺序即语义分组：行情基准 → 支撑/压力 → 最终建议 → 触发条件 → 判定。
    ★ `feasible` 的口径是**风险收益比是否达标**，不是「值不值得买」；
      `rr_ratio` 也只是展示值，真正的下单闸门在 `engine.pick` 的风险预算里。
    """

    ts_code: str
    name: str = ""
    theme: str = ""
    date: str = ""
    #: 执行口径：next_open（默认，与回测 entry_at_open 对齐）| pullback（旧回踩买区）
    entry_mode: str = "next_open"

    last_close: float = 0.0
    atr14: float = 0.0
    atr_pct: float = 0.0

    # 三类候选价位
    supports: list[dict] = field(default_factory=list)     # 支撑位（自高到低）
    resistances: list[dict] = field(default_factory=list)  # 压力位（自低到高）

    # 最终建议
    buy_low: float = 0.0
    buy_high: float = 0.0
    stop_loss: float = 0.0
    take_profit_1: float = 0.0
    take_profit_2: float = 0.0
    rr_ratio: float = 0.0

    entry_trigger: str = ""   # 触发条件（什么情况下才买）
    exit_trigger: str = ""    # 卖出条件
    feasible: bool = False    # 是否满足最低风险收益比
    verdict: str = ""
    notes: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """浅拷贝成 dict（`supports`/`resistances` 等列表仍是同一引用）。"""
        return self.__dict__.copy()


def _pro():
    """取带限流的 pro（延迟导入，避免模块 import 时就联网）。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def _get_daily(pro, code: str, end: str, days: int = 160) -> list[dict]:
    """取日线（**不复权**，与回测口径一致），按日期升序。

    走 datahub.daily_history：命中 data/daily/<code>.json 缓存则不再请求接口。
    """
    start = (datetime.strptime(end, "%Y%m%d") - timedelta(days=int(days * 1.7))
             ).strftime("%Y%m%d")
    return [{"trade_date": r["trade_date"], "open": r["open"], "high": r["high"],
             "low": r["low"], "close": r["close"], "vol": r["vol"],
             "amount": r["amount"], "pct_chg": r["pct_chg"]}
            for r in load_one(pro, code, start, end)]


def atr(rows: list[dict], n: int = 14) -> float:
    """真实波幅均值。用 Wilder 平滑。"""
    if len(rows) < n + 1:
        return 0.0
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < n:
        return sum(trs) / len(trs) if trs else 0.0
    a = sum(trs[:n]) / n
    for t in trs[n:]:
        a = (a * (n - 1) + t) / n
    return a


def find_pivots(rows: list[dict], left: int = 3, right: int = 3) -> tuple[list, list]:
    """分形法找摆动高低点（pivot）。返回 (高点列表, 低点列表)，元素为 (idx, price)。"""
    highs, lows = [], []
    n = len(rows)
    for i in range(left, n - right):
        seg_h = [rows[j]["high"] for j in range(i - left, i + right + 1)]
        seg_l = [rows[j]["low"] for j in range(i - left, i + right + 1)]
        if rows[i]["high"] == max(seg_h) and seg_h.count(rows[i]["high"]) == 1:
            highs.append((i, rows[i]["high"]))
        if rows[i]["low"] == min(seg_l) and seg_l.count(rows[i]["low"]) == 1:
            lows.append((i, rows[i]["low"]))
    return highs, lows


def _cluster(levels: list[float], tol_pct: float = 0.015) -> list[float]:
    """把相近价位聚成一簇，取均值代表（密集成交区）。"""
    if not levels:
        return []
    lv = sorted(levels)
    out, grp = [], [lv[0]]
    for x in lv[1:]:
        if abs(x - grp[-1]) / grp[-1] <= tol_pct:
            grp.append(x)
        else:
            out.append(sum(grp) / len(grp))
            grp = [x]
    out.append(sum(grp) / len(grp))
    return out


def build_supports(rows: list[dict], last: float) -> list[dict]:
    """构建支撑位（自高到低排列），全部低于当前价。"""
    out: list[dict] = []
    closes = [r["close"] for r in rows]
    # 1) 均线支撑
    for w in (5, 10, 20, 60):
        if len(closes) >= w:
            ma = sum(closes[-w:]) / w
            if ma < last:
                out.append({"price": round(ma, 2), "kind": f"MA{w}",
                            "weight": 0.8 if w <= 20 else 0.6})
    # 2) 摆动低点（近 120 日）
    _, lows = find_pivots(rows[-120:])
    for _, p in lows:
        if p < last:
            out.append({"price": round(p, 2), "kind": "前低", "weight": 1.0})
    # 3) 跳空缺口下沿
    for i in range(1, len(rows)):
        if rows[i]["low"] > rows[i - 1]["high"] * 1.005:  # 向上跳空
            gap = rows[i - 1]["high"]
            if gap < last:
                out.append({"price": round(gap, 2), "kind": "缺口下沿", "weight": 1.1})
    # 聚合
    out.sort(key=lambda x: -x["price"])
    return out[:8]


def build_resistances(rows: list[dict], last: float) -> list[dict]:
    """构建压力位（自低到高排列），全部高于当前价。"""
    out: list[dict] = []
    # 1) 摆动高点
    highs, _ = find_pivots(rows[-120:])
    for _, p in highs:
        if p > last:
            out.append({"price": round(p, 2), "kind": "前高", "weight": 1.0})
    # 2) 区间最高（近 60/120 日）
    if len(rows) >= 60:
        h60 = max(r["high"] for r in rows[-60:])
        if h60 > last:
            out.append({"price": round(h60, 2), "kind": "60日最高", "weight": 1.2})
    if len(rows) >= 120:
        h120 = max(r["high"] for r in rows[-120:])
        if h120 > last:
            out.append({"price": round(h120, 2), "kind": "120日最高", "weight": 1.3})
    # 3) 整数关口（心理位）
    base = 10 ** (len(str(int(last))) - 1)
    for mult in (1, 1.2, 1.5, 2, 2.5, 3):
        p = round(base * mult, 2)
        if p > last * 1.02:
            out.append({"price": p, "kind": "整数关口", "weight": 0.5})
    out.sort(key=lambda x: x["price"])
    # 去重（1.5% 内合并）
    dedup = []
    for x in out:
        if not dedup or abs(x["price"] - dedup[-1]["price"]) / dedup[-1]["price"] > 0.015:
            dedup.append(x)
    return dedup[:8]


@dataclass
class Levels:
    """纯计算出来的价位结构（无 IO、无副作用）。"""
    last: float = 0.0
    last_pct: float = 0.0
    atr: float = 0.0
    atr_pct: float = 0.0
    is_limit_up: bool = False
    buy_low: float = 0.0
    buy_high: float = 0.0
    entry_mid: float = 0.0
    entry_ref: float = 0.0   # ★ tp/stop 的基准价（默认 = entry_mid；见 ZONE_REF）
    stop_loss: float = 0.0
    take_profit_1: float = 0.0
    take_profit_2: float = 0.0
    rr_ratio: float = 0.0
    risk: float = 0.0
    t1_mult: float = 0.0
    t2_mult: float = 0.0
    anchor_kind: str = ""
    anchor: float = 0.0
    sl_name: str = ""
    sl_struct: float = 0.0
    supports: list[dict] = field(default_factory=list)
    resistances: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# 止盈 ATR 倍数（按信号日强度分档）。★ 回测扫参改这里，线上同步生效。
# ★ 2026-09-30 二次标定（组合层 + 挂单口径，见 scripts/backtest_plan_portfolio.py）：
#   单笔期望对离场几何**几乎不敏感**（可选停时定理：漂移为零的路径上任何停时期望相同），
#   但**换手率决定总成本** —— 0.4%/次往返，年换手 296 次就是 118% 的年度成本。
#   20 仓位组合实测（同一入场信号，只改离场几何；**挂单池 1 只/题材**）：
#     年换手 296 次（tp2.5/stop2.5）→ 期末 −1.5%
#     年换手 148 次（tp3.5/stop4.0）→ 期末 +19.9%
#     年换手  71 次（tp6.0/stop6.0）→ 期末 +87.2%，回撤 21.7%
#   ⇒ 当时读作「宽止盈 + 宽止损 + 长持有 = 少交易 = 少付成本」。
#
# ★★ 2026-09-30 三次复核（**推翻了上面这条结论**，见 README 2.9）：
#   把「挂单池」从 1 只/题材换成 3 只/题材（= 线上 engine/theme_pick.py --top 3 的口径），
#   同一几何从 +87.2% 掉到 +16.59%，名次从全场第一掉到中下游；整体名次翻转。
#   全部 16 个观测（11 几何 × 2 池大小）中位 +27.5%，跑赢上证(+29.31%)的只有 8/16。
#   ⇒ **不存在"最优几何"。** 上面那组数字是挂单池大小的产物，不是策略优势。
#
# ★★ 2026-10-18 四次复核：**止损宽度**这一维是稳健的（两种池大小下排名一致）
#   组合层 100 万 / 20 仓 / 真实费率，同一批信号、同一几何，只改止损：
#
#   | 池 | 止损 6×ATR（旧） | 12×ATR（新） | 无止损 |
#   |---|---|---|---|
#   | 1 只/题材 | +34.96% / 回撤 25.06% | +68.77% / 19.95% | +100.84% / 19.90% |
#   | 3 只/题材（线上 --top 3） | +29.43% / **32.51%** | **+59.28% / 22.85%** | +61.79% / 21.74% |
#
#   ⇒ 6×ATR 在两个池下都**同时最亏且回撤最大**：它在日内噪声里被扫掉 43/196 笔，
#     那 43 笔是"把浮亏锁死"，无止损时它们变成继续持有、多数回到正值。
#   ⇒ 12×ATR ≈ −45% 不是止损、是**熔断**（线上只触发 7 次），
#     持平无止损的回撤保护、只少赚 2.5pp ⇒ **采纳 12×ATR**。
#   注：这里比的是「止损宽度」这**一维**，不是"找最优几何"——上一段那条否定依然成立。
TP_MULTS = {"limit_up": (2.5, 6.0), "strong": (6.0, 9.0), "normal": (6.0, 9.0)}
# ★ 2026-11-05 P1-2：几何参数统一从 config/strategy.py 取，禁止就地写死
#   （此前 3 个回测脚本写死 6.0，与这里的 12.0 已漂移，导致回测报告口径与线上不符）
try:
    from config.strategy import (TP_ATR_MULT, STOP_ATR_MULT, MAX_HOLD_DAYS)  # noqa: F401
except ImportError:                                  # 独立运行时的兜底
    STOP_ATR_MULT = 12.0      # 低吸路径执行止损：entry_mid − 12×ATR（灾难刹车，勿再调窄）
    MAX_HOLD_DAYS = 120
STRONG_PCT = 5.0          # 涨幅 >= 该值视为强势股
LIMIT_UP_PCT = 9.8        # 涨停判定

# ---- ★ 买区几何（2026-10-01 参数化，默认值 = 参数化之前的硬编码值）----
#   为什么要参数化：买区下沿原本被 `last × 0.92` 卡住 ⇒ **任何超过约 8% 的跳空低开
#   都会「穿透整个买区」**。而买单是**前一交易日预挂**的限价单（@buy_high），
#   跳空低开时它必然以开盘价成交 ⇒ 成交价落在你**本来没打算买**的价位上。
#   2026-10-01 实测：110 次成交里 **46 次（42%）** 是这种穿透成交，
#   剔除它们收益从 +146.74% 掉到 +56.31%（Δ −90.43pp）。
#   ⇒ 正确的解法不是「事后拒单」，而是**让买区本身去覆盖跳空**
#     （下沿放宽、宽度调整），使成交价仍然落在你愿意支付的区间内。
#   本节所有常量都是**可选覆盖项的默认值**；不改它们 ⇒ 与参数化前逐位一致。
#     实测验收：`scripts/backtest_exec_reality.py` 的 V0 必须仍为 +146.74%。
ZONE_LOW_ATR = 0.4        # 买区下沿 = 锚点 − 该倍数×ATR
ZONE_HIGH_ATR = 0.5       # 买区上沿 = 锚点 + 该倍数×ATR
ZONE_FLOOR_PCT = 0.92     # 买区下沿的绝对地板（× 信号日收盘价）
ZONE_CAP_PCT = 1.005      # 买区上沿的绝对天花板（× 信号日收盘价）
ANCHOR_FALLBACK_ATR = 1.0  # 找不到近端支撑时，锚点 = last − 该倍数×ATR
ANCHOR_NEAR_ATR = 2.2     # 「近端支撑」的搜索半径（last − 该倍数×ATR 以内）
# ★ 止盈/止损的**基准价**（`entry_ref`）。mid = 买区中点（参数化前的口径）。
#   2026-10-01 发现的自洽性缺陷：执行口径里买单是挂在 `buy_high` 的限价单，
#   成交价 = min(open, buy_high) ⇒ **正常成交价就是买区上沿**；
#   而止盈/止损却锚在买区**中点** ⇒ 每笔被买区宽度吃掉 `w/2` 的止盈
#   ⇒ **买区越宽，止盈被侵蚀越多**（这就是「放宽地板反而单调掉收益」的机制）。
#   `high` = 用买区上沿（= 挂单价）作基准，消除该系统性偏差。
#   实测见 scripts/optimize_buy_zone.py 的 W 族（`zone_ref`）。
ZONE_REF = "mid"

# ---- 离场模式（2026-09-30 由挂单口径回测标定，见 scripts/backtest_orderflow.py）----
#   "tp1_full" = 触及第一止盈**全部清仓**（默认）
#   "tp12"     = 止盈1 减半 + 止盈2 清仓（改造前的默认）
# 实测（41,520 笔成交、结构止损、其余参数完全相同）：
#     两段式 tp12  : 中位 −1.74%、胜率 37.8%、平均持有 9.5 日
#     单段 tp1_full: 中位 +2.11%、胜率 50.9%、平均持有 5.2 日
# ⇒ 在止损有效的前提下，把仓位分两段反而让浮盈在第二段被打回去。
EXIT_MODE = "tp1_full"

# ---- 可下单闸门（2026-09-30 重定义）----
# ★ 旧闸门 rr_ratio >= 2.0 已废弃。挂单口径回测按计划 rr 分桶（同一批成交样本）：
#     rr∈[1.0,1.5) n=30461 中位 +2.61% 胜率 52.9%   ← 表现最好
#     rr∈[1.5,2.0) n= 6642 中位 −3.36% 胜率 47.9%
#     rr∈[2.0,2.5) n= 2222 中位 −3.06% 胜率 46.3%
#     rr≥3.0       n= 1005 中位 −2.84% 胜率 33.2%
#   胜率随 rr **单调下降** —— rr 只能靠「止损更近」或「止盈更远」做大，两者都不利。
#   旧闸门恰好拦掉了表现最好、且占样本 73% 的那一档 ⇒ 线上长期输出 0 条推荐。
#   新闸门只做**风险预算**判断（不是收益预测）：方案结构完整 + 止损距离可承受。
#   ★ 2026-09-30 二次标定后几何变宽（止损 6×ATR ≈ 20~25%，止盈 6×ATR ≈ 20~25%），
#     故风险预算上限同步放宽；这个数字是**单笔最大回撤预算**，不是收益预测。
#   ★ 12×ATR 的止损距离 ≈ 45%（ATR≈3.7%），故上限放宽到 75%：
#     此时它不再是"风险预算"，而是**灾难刹车是否落在合理范围**的健全性检查。
MAX_RISK_PCT = 75.0       # 止损距买区中值的上限（灾难刹车口径，非风险预算）
MIN_REWARD_PCT = 10.0     # 止盈距离下限（须显著覆盖 0.4% 往返成本）


def compute_levels(rows: list[dict],
                   tp_mults: dict | None = None,
                   stop_atr_mult: float | None = None,
                   exit_mode: str | None = None,
                   zone: dict | None = None,
                   tp_pct: float | None = None) -> Levels | None:
    """纯函数：由日线序列算出 **买区 / 止损 / 双止盈 / 盈亏比**。

    ★ 线上 plan() 与回测 scripts/backtest_orderflow.py、backtest_plan_portfolio.py
      **共用本函数** —— 这是「回测口径 == 线上口径」的硬要求（审计陷阱 136）。
      哪一侧单独改倍数，都会让回测结论与实际下单方案脱钩。

    rows : 按 trade_date 升序的日线，**最后一根必须是信号日**。不足 30 根返回 None。
    tp_mults : 可选覆盖 TP_MULTS（回测扫参用），键为 limit_up / strong / normal。
    stop_atr_mult : 可选覆盖 STOP_ATR_MULT。**<= 0 表示不设止损**（回测对照用）。
    exit_mode : 可选覆盖 EXIT_MODE（回测扫参用）。
    tp_pct : ★ 2026-10-20 新增。**按固定百分比止盈**（如 0.22 = +22%），
        替代「N×ATR」。用于把「ATR 归一化」与「固定百分比」两个效应分离 ——
        若某因子在 ATR 口径下失效、在固定百分比口径下恢复，则失效原因是**几何**而非因子。
        `None`（默认）= 原 ATR 口径，逐位不变。
    zone : ★ 可选覆盖**买区几何**（回测扫参用）。可含键：
        zone_low_atr / zone_high_atr / zone_floor_pct / zone_cap_pct /
        anchor_fallback_atr / anchor_near_atr / **zone_ref**。
        `zone_ref` ∈ {"mid"(默认), "high", "low"} 或 **0~1 的数值**（在买区内的相对位置：
        0=下沿 / 0.5=中点 / 1=上沿）—— 决定止盈/止损的**基准价** `entry_ref`。
        **不传 = 用模块常量**，与参数化之前逐位一致（验收见 backtest_exec_reality 的 V0）。
    """
    if len(rows) < 30:
        return None
    mm = dict(TP_MULTS)
    if tp_mults:
        mm.update(tp_mults)
    sm = STOP_ATR_MULT if stop_atr_mult is None else float(stop_atr_mult)
    xm = exit_mode or EXIT_MODE
    # ★ 买区几何：不传就用常量（保证默认口径不变）
    z = zone or {}
    z_low = float(z.get("zone_low_atr", ZONE_LOW_ATR))
    z_high = float(z.get("zone_high_atr", ZONE_HIGH_ATR))
    z_floor = float(z.get("zone_floor_pct", ZONE_FLOOR_PCT))
    z_cap = float(z.get("zone_cap_pct", ZONE_CAP_PCT))
    z_fb = float(z.get("anchor_fallback_atr", ANCHOR_FALLBACK_ATR))
    z_near = float(z.get("anchor_near_atr", ANCHOR_NEAR_ATR))
    z_ref_raw = z.get("zone_ref", ZONE_REF)
    if isinstance(z_ref_raw, (int, float)) and not isinstance(z_ref_raw, bool):
        # 数值 = 在买区内的**相对位置**：0.0 = 下沿，0.5 = 中点，1.0 = 上沿
        z_ref_num = min(max(float(z_ref_raw), 0.0), 1.0)
        z_ref = f"num{z_ref_num:g}"
    else:
        z_ref_num = None
        z_ref = str(z_ref_raw or ZONE_REF).strip().lower()

    lv = Levels()
    last = float(rows[-1]["close"])
    lv.last = last
    lv.last_pct = float(rows[-1].get("pct_chg") or 0)
    a = atr(rows, 14)
    lv.atr = a
    lv.atr_pct = round(a / last * 100, 2) if last else 0.0
    if a <= 0 or last <= 0:
        return None

    lv.supports = build_supports(rows, last)
    lv.resistances = build_resistances(rows, last)
    lv.is_limit_up = lv.last_pct >= LIMIT_UP_PCT

    # ---------------- 买入区间 ----------------
    if lv.is_limit_up:
        day_low = float(rows[-1]["low"])
        lv.buy_low = round(last * 1.01, 2)
        lv.buy_high = round(min(last * 1.04, last + 1.0 * a), 2)
        if lv.buy_low > lv.buy_high:      # 低波动个股保序
            lv.buy_low, lv.buy_high = lv.buy_high, lv.buy_low
        lv.stop_loss = round(min(day_low, last * 0.95) * 0.995, 2)
        lv.notes.append(
            f"★ 该股当日涨停（+{lv.last_pct:.1f}%）：买点设在次日溢价区 "
            f"{lv.buy_low}~{lv.buy_high}，止损设在涨停板最低价 "
            f"{round(day_low, 2)} 下方（打板战的固有成本）")
    else:
        near_sup = [s for s in lv.supports if s["price"] >= last - z_near * a]
        if near_sup:
            best = max(near_sup, key=lambda s: s["weight"])
            lv.anchor, lv.anchor_kind = best["price"], best["kind"]
        else:
            lv.anchor, lv.anchor_kind = last - z_fb * a, f"{z_fb:g}×ATR回撤"
        lv.buy_low = round(max(lv.anchor - z_low * a, last * z_floor), 2)
        lv.buy_high = round(min(lv.anchor + z_high * a, last * z_cap), 2)
        if lv.buy_low > lv.buy_high:
            lv.buy_low, lv.buy_high = lv.buy_high, lv.buy_low

        ma20 = sum(r["close"] for r in rows[-20:]) / 20
        _, lows = find_pivots(rows[-60:])
        recent_low = min([x for _, x in lows], default=last - 3 * a)
        # 结构止损只作**参考位**保留；执行止损用宽 ATR 止损（结构止损 ≈1×ATR 落在日内噪声里）
        cands = [("买区下沿-1ATR", lv.buy_low - 1.0 * a), ("最近前低", recent_low * 0.995)]
        if ma20 < lv.buy_low:
            cands.append(("MA20失守", ma20 * 0.99))
        lv.sl_name, sl_struct = max(cands, key=lambda x: x[1])
        lv.sl_struct = round(sl_struct, 2)
        lv.notes.append(f"买点锚定于最强近端支撑：{lv.anchor_kind} @ {lv.anchor}")
        lv.notes.append(f"结构参考位「{lv.sl_name}」= {lv.sl_struct}（跌破视为题材逻辑走坏，减仓参考）")

    # ---------------- 止损 / 止盈（执行口径）----------------
    lv.entry_mid = (lv.buy_low + lv.buy_high) / 2
    # ★ 基准价 `entry_ref`：默认 = 买区中点（与参数化前逐位一致）。
    #   执行口径下买单挂在买区**上沿**、成交价 = min(open, buy_high)，
    #   故 `zone_ref="high"` 才是「按实际成交价算止盈」的自洽口径。
    if z_ref_num is not None:
        lv.entry_ref = lv.buy_low + (lv.buy_high - lv.buy_low) * z_ref_num
    elif z_ref == "high":
        lv.entry_ref = lv.buy_high
    elif z_ref == "low":
        lv.entry_ref = lv.buy_low
    else:
        lv.entry_ref = lv.entry_mid
    if not lv.is_limit_up:
        # 执行止损：宽 ATR 止损。★ 涨停股分支不适用（未参与标定），保持其结构止损
        # sm <= 0 表示「不设止损」（仅回测对照用，线上不会传这个值）
        lv.stop_loss = round(lv.entry_ref - sm * a, 2) if sm > 0 else 0.0
        # ★ 2026-11-03（盘中实测 bug）：止损价必须 > 0。
        #   12×ATR 是"灾难刹车"，对高波动股会算出**负价格**：
        #   盘中实测 粤传媒 −0.55、新华文轩 −4.65、欢瑞世纪 −0.72（atr_pct 8~10%）。
        #   负价不可能成交，且会让 risk_pct 凭空变成 100%+、把所有票挡在闸门外。
        #   ⇒ 下限截断并留痕，让"ATR 过大"这件事在报告里看得见，而不是伪装成"风险率超标"。
        if sm > 0 and lv.stop_loss <= 0:
            lv.notes.append(
                f"⚠ 12×ATR 止损位为 {lv.stop_loss}（≤0，ATR 过大）⇒ 按 0.01 截断；"
                f"该股风险预算必然超限，属「波动太大不适合低吸」而非「风险率算错」")
            lv.stop_loss = 0.01
    if lv.is_limit_up:
        lv.t1_mult, lv.t2_mult = mm["limit_up"]
    elif lv.last_pct >= STRONG_PCT:
        lv.t1_mult, lv.t2_mult = mm["strong"]
    else:
        lv.t1_mult, lv.t2_mult = mm["normal"]

    atr_t1 = lv.entry_ref + lv.t1_mult * a
    atr_t2 = lv.entry_ref + lv.t2_mult * a
    near_res = [r for r in lv.resistances if r["price"] > lv.entry_ref * 1.03]
    if tp_pct is not None and tp_pct > 0:
        # ★ 固定百分比止盈（分离实验用）：与 ATR 无关，所有票同一目标涨幅。
        lv.take_profit_1 = round(lv.entry_ref * (1 + tp_pct), 2)
        lv.take_profit_2 = round(lv.entry_ref * (1 + tp_pct * 1.5), 2)
        lv.notes.append(f"止盈按**固定百分比**：{lv.take_profit_1}"
                        f"（+{tp_pct * 100:.0f}%）")
    else:
        lv.take_profit_1 = round(atr_t1, 2)
        lv.take_profit_2 = (round(max(atr_t2, near_res[min(1, len(near_res) - 1)]["price"]), 2)
                            if near_res else round(atr_t2, 2))
    if tp_pct is not None and tp_pct > 0:
        pass          # 上面已写 notes
    elif xm == "tp1_full":
        lv.notes.append(
            f"止盈按 ATR：{lv.take_profit_1}（{lv.t1_mult}×ATR）**一次性清仓**；"
            f"第二目标 {lv.take_profit_2}（{lv.t2_mult}×ATR）仅作参考")
    else:
        lv.notes.append(
            f"止盈按 ATR：第一 {lv.take_profit_1}（{lv.t1_mult}×ATR，减半仓）、"
            f"第二 {lv.take_profit_2}（{lv.t2_mult}×ATR，让利润奔跑）")

    # ---------------- 盈亏比 ----------------
    lv.risk = lv.entry_ref - lv.stop_loss
    reward = lv.take_profit_1 - lv.entry_ref
    lv.rr_ratio = round(reward / lv.risk, 2) if lv.risk > 0 else 0.0
    return lv


def plan(ts_code: str, date: str, theme: str = "", name: str = "") -> PricePlan:
    """生成一只股票的买卖点方案（IO 壳：取数 → compute_levels → 文案）。"""
    pro = _pro()
    p = PricePlan(ts_code=ts_code, name=name, theme=theme, date=date)
    rows = _get_daily(pro, ts_code, date, days=160)
    if len(rows) < 30:
        p.verdict = "历史K线不足30根，无法计算"
        return p

    lv = compute_levels(rows)
    if lv is None:
        p.verdict = "ATR 或收盘价不可用，无法计算"
        return p

    a = lv.atr
    p.entry_mode = ENTRY_MODE
    p.last_close = round(lv.last, 2)
    p.atr14 = round(a, 3)
    p.atr_pct = lv.atr_pct
    p.metrics = {"bars": len(rows), "last_pct_chg": round(lv.last_pct, 2),
                 "is_limit_up": lv.is_limit_up}
    p.supports = lv.supports
    p.resistances = lv.resistances
    p.buy_low = lv.buy_low
    p.buy_high = lv.buy_high
    p.stop_loss = lv.stop_loss
    p.take_profit_1 = lv.take_profit_1
    p.take_profit_2 = lv.take_profit_2
    p.notes.extend(lv.notes)

    if not lv.is_limit_up:
        if ENTRY_MODE == "next_open":
            p.entry_trigger = (
                f"① 【主路径】T+1 开盘价买入（与回测 entry_at_open 同口径），"
                f"不挂回踩单；买区 {p.buy_low}~{p.buy_high} 仅作风险参考；"
                f"② 【备选】若开盘价高于买区上沿 2% 以上，等回踩 {p.buy_high} 附近"
                f"再买（仓位减半）；"
                f"③ 【弃单】若开盘价低于买区下沿 {p.buy_low} → 当日放弃："
                f"跳空穿透买区意味着「趋势未稳」，不接正在下跌的价"
            )
        else:
            p.entry_trigger = (
                f"① 回踩 {p.buy_low}~{p.buy_high} 区间且分时不破（缩量止跌）→ 买入；"
                f"② 或放量（>5日均量1.3倍）突破 "
                f"{p.resistances[0]['price'] if p.resistances else round(lv.last * 1.03, 2)} "
                f"并站稳 → 突破买入（仓位减半）；"
                f"③ 【弃单】若开盘价已跌破买区下沿 {p.buy_low} → 当日放弃："
                f"跳空穿透整个买区意味着「回踩不破」前提已失效，不抄正在崩塌的价"
            )
    else:
        day_low = float(rows[-1]["low"])
        p.entry_trigger = (
            f"① 【半路买入】次日高开 1%~4% 且分时不破均价线 → 介入，买区 "
            f"{p.buy_low}~{p.buy_high}；"
            f"② 【回踩买入】次日回踩涨停板低位 {round(day_low, 2)} 附近不破 → 低吸；"
            f"③ 【放弃】次日一字板或高开 >7% 则放弃（追高风险大）"
        )
    if EXIT_MODE == "tp1_full":
        p.exit_trigger = (
            f"① 触及 {p.take_profit_1} 全部清仓；"
            f"② 跌破 {p.stop_loss} 无条件止损；"
            f"③ 板块转入「高潮期/退潮期」时不论盈亏减仓。"
            f"（{p.take_profit_2} 是第二目标参考位，仅在改用两段式时使用）"
        )
    else:
        p.exit_trigger = (
            f"① 触及 {p.take_profit_1} 减半仓；② 触及 {p.take_profit_2} 清仓；"
            f"③ 跌破 {p.stop_loss} 无条件止损；④ 板块转入「高潮期/退潮期」时不论盈亏减仓"
        )

    # ---- 可下单判定（风险预算闸门，不是收益预测）----
    em = lv.entry_ref
    risk_pct = (lv.risk / em * 100) if em > 0 else 0.0
    reward_pct = ((p.take_profit_1 - em) / em * 100) if em > 0 else 0.0
    p.metrics["risk_pct"] = round(risk_pct, 2)
    p.metrics["stop_distance_pct"] = round(risk_pct, 2)
    # ★ 2026-11-14 注：字段名沿用历史，含义是「止损距离上限（%）」，不是
    #   config.RISK_PER_TRADE_PCT 的「单笔风险预算（1%）」—— 同名不同义，勿混用。
    p.metrics["risk_budget_pct"] = MAX_RISK_PCT
    p.metrics["stop_band"] = ("正常" if risk_pct <= 10
                              else "偏宽" if risk_pct <= MAX_STOP_PCT else "过宽")
    p.metrics["stop_enforced"] = bool(ENFORCE_STOP_PCT)
    p.metrics["reward_pct"] = round(reward_pct, 2)
    p.metrics["rr_note"] = "rr 无正向区分度，仅作展示，不参与筛选"
    p.rr_ratio = lv.rr_ratio
    p.feasible = (lv.risk > 0 and risk_pct <= MAX_RISK_PCT
                  and reward_pct >= MIN_REWARD_PCT)
    if ENFORCE_STOP_PCT and risk_pct > MAX_STOP_PCT:
        p.feasible = False
    if not p.feasible:
        why = []
        if lv.risk <= 0:
            why.append("止损位不在买区下方")
        if risk_pct > MAX_RISK_PCT:
            why.append(f"止损距离 {risk_pct:.1f}% 超过 {MAX_RISK_PCT:.0f}% 风险预算")
        if reward_pct < MIN_REWARD_PCT:
            why.append(f"止盈距离仅 {reward_pct:.1f}%")
        p.verdict = "不建议进场：" + "；".join(why)
    else:
        _entry = ("T+1 开盘买入" if ENTRY_MODE == "next_open"
                  else f"买区 {p.buy_low}~{p.buy_high}")
        _prefix = ("可下单（需额外仓位约束）" if risk_pct > MAX_STOP_PCT
                   else "可下单")
        p.verdict = (f"{_prefix}：{_entry}；"
                     f"止损 {p.stop_loss}（止损距离 {risk_pct:.1f}%），"
                     f"止盈 {p.take_profit_1}（{reward_pct:+.1f}%）")
        if risk_pct > MAX_STOP_PCT:
            p.verdict += (f"；⚠ 超过 {MAX_STOP_PCT:.0f}% 展示阈值，"
                          f"属“{p.metrics['stop_band']}”，勿按常规仓位执行")
    return p


def main() -> int:
    """CLI：给指定代码算买卖点，落 `data/levels/levels_<date>.json`（冻结写入）。

    `--codes` 必填（逗号分隔）；日期不传取最近已完成交易日。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--codes", required=True, help="逗号分隔，如 000002.SZ,600048.SH")
    ap.add_argument("--theme", default="")
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.date, _src = resolve_trade_date(args.date)

    pro = _pro()
    try:
        nb = pro.stock_basic(exchange="", list_status="L",
                             fields="ts_code,name")
        nm = {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        nm = {}

    out = {}
    for code in [c.strip() for c in args.codes.split(",")]:
        p = plan(code, args.date, theme=args.theme, name=nm.get(code, code))
        out[code] = p.to_dict()
        print(f"\n===== {p.name} ({code}) 现价 {p.last_close} =====", file=sys.stderr)
        print(f"   买入区间: {p.buy_low} ~ {p.buy_high}", file=sys.stderr)
        print(f"   止损位  : {p.stop_loss}", file=sys.stderr)
        print(f"   止盈位  : {p.take_profit_1} / {p.take_profit_2}", file=sys.stderr)
        print(f"   风险收益比: {p.rr_ratio}  -> {p.verdict}", file=sys.stderr)

    pth = LEVEL_DIR / f"levels_{args.date}.json"
    # ★ P1-2（2026-10-04）：接入内容冻结（CLI 落盘路径；`compute_levels`/`plan()`
    #   的**计算**完全不受影响 —— 线上与回测仍共用同一份实现，纪律 11）。
    _st, _det = frozen_write_json(pth, out, label="levels", artifact_date=args.date)
    if _st in REFUSED_STATUSES:
        print(f"[levels] ⚠ 未写入（{_st}）—— 该日价位已封存且内容不同；"
              f"旧内容已保留。确要覆盖请加 QUANT_FREEZE=0 重跑。", file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"\n[levels] → {pth}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
