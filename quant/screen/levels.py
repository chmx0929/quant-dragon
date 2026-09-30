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

风险收益比要求
-------------
默认要求 (卖出价 - 买入价) / (买入价 - 止损价) >= 2.0，否则不给建议。
这是为了让"能不能买"有客观门槛，而不是凭感觉。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from datahub.daily_history import load_one  # noqa: E402

LEVEL_DIR = DATA_DIR / "levels"
LEVEL_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class PricePlan:
    ts_code: str
    name: str = ""
    theme: str = ""
    date: str = ""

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
        return self.__dict__.copy()


def _pro():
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


def plan(ts_code: str, date: str, theme: str = "", name: str = "",
         rr_min: float = 2.0) -> PricePlan:
    """生成一只股票的买卖点方案。"""
    pro = _pro()
    p = PricePlan(ts_code=ts_code, name=name, theme=theme, date=date)
    rows = _get_daily(pro, ts_code, date, days=160)
    if len(rows) < 30:
        p.verdict = "历史K线不足30根，无法计算"
        return p

    last = rows[-1]["close"]
    p.last_close = round(last, 2)
    a = atr(rows, 14)
    p.atr14 = round(a, 3)
    p.atr_pct = round(a / last * 100, 2) if last else 0.0
    p.metrics = {"bars": len(rows), "last_pct_chg": round(rows[-1]["pct_chg"], 2)}

    p.supports = build_supports(rows, last)
    p.resistances = build_resistances(rows, last)

    # ★ 涨停股特殊性：当日涨停的股票，次日若一字板或高开则**买不到**；
    #   若次日常规开盘，买点也应上移到"昨日涨停价之上"，因为涨停板的
    #   收盘价本身就是最强支撑（封板资金成本线）。
    last_pct = rows[-1]["pct_chg"]
    is_limit_up = last_pct >= 9.8
    limit_price = last  # 涨停价 = 当日收盘价（封板情形）
    p.metrics["is_limit_up"] = is_limit_up

    # ---- 买入区间 ----
    if is_limit_up:
        # 涨停股：不用"下方支撑"做买点（根本等不到），而是用"涨停板确认 + 溢价"
        # 逻辑：次日不破涨停板最低价 = 强势延续；打板/半路买入需接受溢价
        day_low = rows[-1]["low"]
        p.entry_trigger = (
            f"① 【半路买入】次日高开 1%~4% 且分时不破均价线 → 介入，买区 "
            f"{round(limit_price*1.01,2)}~{round(limit_price*1.04,2)}；"
            f"② 【回踩买入】次日回踩涨停板低位 {round(day_low,2)} 附近不破 → 低吸；"
            f"③ 【放弃】次日一字板或高开 >7% 则放弃（追高风险大）"
        )
        p.buy_low = round(limit_price * 1.01, 2)
        p.buy_high = round(min(limit_price * 1.04, limit_price + 1.0 * a), 2)
        # ★ 低波动个股（1×ATR < 1% 涨停价）会让上沿低于下沿，必须保序——
        #   非涨停分支本来就有这个保护，涨停分支此前漏了。
        if p.buy_low > p.buy_high:
            p.buy_low, p.buy_high = p.buy_high, p.buy_low
        # 止损：跌破涨停板最低价（说明封板失败/资金撤退）
        p.stop_loss = round(min(day_low, limit_price * 0.95) * 0.995, 2)
        p.notes.append(
            f"★ 该股当日涨停（+{last_pct:.1f}%），买点按「涨停股专用逻辑」计算："
            f"买在次日溢价区，止损设在涨停板最低价 {round(day_low,2)} 下方")
        p.notes.append("注意：涨停股次日若不回踩就要接受溢价，这是打板战的固有成本")
    else:
        # 普通股：原逻辑（买在最强近端支撑）
        near_sup = [s for s in p.supports if s["price"] >= last - 2.2 * a]
        if near_sup:
            best = max(near_sup, key=lambda s: s["weight"])
            anchor = best["price"]
            p.notes.append(f"买点锚定于最强近端支撑：{best['kind']} @ {anchor}")
        else:
            anchor = last - 1.0 * a
            p.notes.append("近端无明显支撑，买点按 1×ATR 回撤估算")
        p.buy_low = round(max(anchor - 0.4 * a, last * 0.92), 2)
        p.buy_high = round(min(anchor + 0.5 * a, last * 1.005), 2)
        if p.buy_low > p.buy_high:
            p.buy_low, p.buy_high = p.buy_high, p.buy_low

        # 止损：取「买区下沿-1ATR」与「最近前低」中更高的（更早认错）
        ma20 = sum(r["close"] for r in rows[-20:]) / 20
        _, lows = find_pivots(rows[-60:])
        recent_low = min([l for _, l in lows], default=last - 3 * a)
        stop_candidates = [
            ("买区下沿-1ATR", p.buy_low - 1.0 * a),
            ("最近前低", recent_low * 0.995),
        ]
        if ma20 < p.buy_low:
            stop_candidates.append(("MA20失守", ma20 * 0.99))
        sl_name, sl = max(stop_candidates, key=lambda x: x[1])
        p.stop_loss = round(sl, 2)
        p.notes.append(f"止损位取「{sl_name}」= {p.stop_loss}（跌破即认错，不抱幻想）")

    # ---- 止盈 ----
    # ★ 方法论修正（2026-09-30 用涨停股收益分布校准）：
    #   实测：全市场涨停股次日买入，持有3日 均值-0.50%/胜率44%，持有5日
    #   均值-2.94%/胜率37%，但 P75=3.4~5.8%、P90=10.8~13.1%。
    #   含义：涨停股收益是**右偏分布**——多数小亏，少数大赚。
    #   因此止盈策略必须是「第一目标快速兑现 + 第二目标让利润奔跑」，
    #   而不是等压力位。压力位只作为「参考锚」，最终用 ATR 与分布分位数定值。
    entry_mid = (p.buy_low + p.buy_high) / 2
    # 强势股（涨停/放量）给更宽空间
    if is_limit_up:
        t1_mult, t2_mult = 2.5, 6.0
    elif last_pct >= 5:
        t1_mult, t2_mult = 2.0, 4.5
    else:
        t1_mult, t2_mult = 1.8, 3.5
    atr_t1 = entry_mid + t1_mult * a
    atr_t2 = entry_mid + t2_mult * a

    near_res = [r for r in p.resistances if r["price"] > entry_mid * 1.03]
    if near_res:
        p.take_profit_1 = round(atr_t1, 2)
        p.notes.append(
            f"第一止盈 {p.take_profit_1}（{t1_mult}×ATR，快速兑现；"
            f"最近压力位 {near_res[0]['kind']}@{near_res[0]['price']} 作参考，"
            f"若在此处滞涨可提前减仓）")
        p.take_profit_2 = round(max(atr_t2, near_res[min(1, len(near_res)-1)]["price"]), 2)
        p.notes.append(
            f"第二止盈 {p.take_profit_2}（{t2_mult}×ATR / 压力位取高者）——"
            f"★ 强势股收益右偏（历史P90≈13%），第二目标让利润奔跑")
    else:
        p.take_profit_1 = round(atr_t1, 2)
        p.take_profit_2 = round(atr_t2, 2)
        p.notes.append(f"上方无显著压力，止盈按 ATR 推算：{p.take_profit_1} / {p.take_profit_2}")

    # ---- 风险收益比 ----
    risk = entry_mid - p.stop_loss
    reward = p.take_profit_1 - entry_mid
    p.rr_ratio = round(reward / risk, 2) if risk > 0 else 0.0
    p.feasible = p.rr_ratio >= rr_min and risk > 0

    # ---- 触发条件 ----
    if not is_limit_up:
        p.entry_trigger = (
            f"① 回踩 {p.buy_low}~{p.buy_high} 区间且分时不破（缩量止跌）→ 买入；"
            f"② 或放量（>5日均量1.3倍）突破 "
            f"{p.resistances[0]['price'] if p.resistances else round(last*1.03,2)} "
            f"并站稳 → 突破买入（仓位减半）"
        )
    p.exit_trigger = (
        f"① 触及 {p.take_profit_1} 减半仓；② 触及 {p.take_profit_2} 清仓；"
        f"③ 跌破 {p.stop_loss} 无条件止损；④ 板块转入「高潮期/退潮期」时不论盈亏减仓"
    )
    if not p.feasible:
        p.verdict = (f"风险收益比 {p.rr_ratio} < {rr_min}，当前价位不建议直接进场"
                     f"（等回踩至 {p.buy_low} 附近，或换风险收益比更优的标的）")
    else:
        p.verdict = (f"风险收益比 {p.rr_ratio}，方案可行"
                     f"（买入区间 {p.buy_low}~{p.buy_high}，止损 {p.stop_loss}）")
    return p


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20260929")
    ap.add_argument("--codes", required=True, help="逗号分隔，如 000002.SZ,600048.SH")
    ap.add_argument("--theme", default="")
    args = ap.parse_args()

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
    pth.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"\n[levels] → {pth}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
