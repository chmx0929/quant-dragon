#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分时级买点精细化 —— 把日线"买点区间"落成当天可执行的时点与信号。

背景与定位
----------
日线模块（quant/screen/levels.py）回答的是：
    「买哪只票、大概在什么价格区间、止损止盈设在哪」

本模块回答剩下的那个问题：
    「决定要买之后，**当天什么时点、出现什么信号**才真的下手」

两者是上下游关系，不重复：
    日线 → 日级别买点区间 / 止损 / 止盈 / 盈亏比
    分时 → 日内执行时点 / 分时信号 / 日内止损参考

数据源（tushare Pro VIP 实测可用）
----------------------------------
- `stk_mins`  分钟线，freq ∈ {1min,5min,15min,30min,60min}
              实测：5min 返回 49 根/日，1min 返回 241 根/日
- `rt_tick`   实时快照，含买卖五档与当日高低开

★ 关键原则：**不预测，只做信号确认**
  分时买点不给"预测价格"，只给"出现什么形态才算买点成立"。
  这是为了让执行有客观依据，而不是凭盘感。

四种日内买点（按优先级）
------------------------
1. **回踩支撑不破（首选）**：价格触及日线买区下沿，缩量止跌 → 在支撑上方买入
2. **分时均线上穿确认**：价格站上当日 VWAP（成交量加权均价）并回踩不破
3. **放量突破**：突破日线压力位且量能放大 1.3 倍以上 → 追突破（仓位减半）
4. **尾盘定投（兜底）**：若全天未给信号但仍在买区内，14:30-14:50 分批建仓

日内止损（比日线止损更早）
--------------------------
- 跌破当日 VWAP 且 15 分钟不收回
- 或跌破日内关键低点
- 两者取先到者。日线止损仍是最后防线。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402

INTRADAY_DIR = DATA_DIR / "intraday"
INTRADAY_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class IntradayPlan:
    """分时买点方案（日线买区 + 分时量能特征的交叉验证结果）。

    ★ 分时粒度对**买入价/选股**已被证伪（README §G），本模块的定位是
      「日线买区的执行时点参考」——不要拿它去改选股结论。
    """

    ts_code: str
    name: str = ""
    date: str = ""                 # 分析用的历史交易日（用于校准）
    freq: str = "5min"

    vwap_day: float = 0.0          # 当日成交量加权均价
    day_open: float = 0.0
    day_high: float = 0.0
    day_low: float = 0.0
    day_close: float = 0.0

    # 日线买区（由 levels 传入）
    buy_low: float = 0.0
    buy_high: float = 0.0
    day_stop: float = 0.0

    # 分时观察点
    time_slots: list[dict] = field(default_factory=list)   # 各时段量能/价格特征
    signals: list[dict] = field(default_factory=list)      # 识别出的分时信号
    intraday_stop: float = 0.0                              # 日内止损参考
    action_script: list[str] = field(default_factory=list)  # 可执行的动作清单
    notes: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """浅拷贝成 dict（`time_slots`/`signals` 等列表仍是同一引用）。"""
        return self.__dict__.copy()


def _pro():
    """取带限流的 pro（延迟导入）——`stk_mins` 有独立限额，必须走限流器。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def fetch_mins(pro, code: str, day: str, freq: str = "5min") -> list[dict]:
    """抓取指定日期的分钟线，按时间升序。"""
    try:
        df = pro.stk_mins(ts_code=code, freq=freq,
                          start_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 09:00:00",
                          end_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 15:30:00")
    except Exception as e:  # noqa: BLE001
        print(f"[intraday] {code} 分钟线失败: {e}", file=sys.stderr)
        return []
    if not len(df):
        return []
    df = df.sort_values("trade_time")
    out = []
    for _, r in df.iterrows():
        out.append({
            "t": str(r["trade_time"]),
            "hm": str(r["trade_time"])[11:16],
            "open": float(r["open"]), "high": float(r["high"]),
            "low": float(r["low"]), "close": float(r["close"]),
            "vol": float(r.get("vol") or 0), "amount": float(r.get("amount") or 0),
        })
    return out


def _vwap(bars: list[dict]) -> float:
    """成交量加权均价 = Σ成交额 / Σ成交量；无成交量返回 0。

    ★ 依赖行情源里 `amount` 与 `vol` **同单位体系**（分钟线同为手/千元），
      单位不一致时这里不会报错，只会算出一个合理但错误的均价。
    """
    tv = sum(b["vol"] for b in bars)
    ta = sum(b["amount"] for b in bars)
    return ta / tv if tv else 0.0


def _slot_stats(bars: list[dict]) -> list[dict]:
    """把一天切成 5 个时段，看量能与价格贡献。"""
    slots = [("09:30-10:00", "09:30", "10:00"), ("10:00-10:30", "10:00", "10:30"),
             ("10:30-11:30", "10:30", "11:30"), ("13:00-14:00", "13:00", "14:00"),
             ("14:00-15:00", "14:00", "15:00")]
    total_v = sum(b["vol"] for b in bars) or 1
    out = []
    for label, s, e in slots:
        sub = [b for b in bars if s <= b["hm"] < e]
        if not sub:
            out.append({"slot": label, "vol_pct": 0.0, "price_chg_pct": 0.0,
                        "vol": 0, "n": 0})
            continue
        v = sum(b["vol"] for b in sub)
        p0, p1 = sub[0]["open"], sub[-1]["close"]
        out.append({
            "slot": label, "vol": v, "n": len(sub),
            "vol_pct": round(v / total_v * 100, 1),
            "price_chg_pct": round((p1 / p0 - 1) * 100, 2) if p0 else 0.0,
        })
    return out


def build_plan(ts_code: str, day: str, name: str = "", freq: str = "5min",
               buy_low: float = 0.0, buy_high: float = 0.0,
               day_stop: float = 0.0) -> IntradayPlan:
    """生成分时买点方案。

    当 buy_low/buy_high 未提供时，本模块会自行从当日分时推导一个
    「回踩确认」区间（使用当日 VWAP 与日内低点），便于独立使用。
    """
    pro = _pro()
    p = IntradayPlan(ts_code=ts_code, name=name, date=day, freq=freq)
    bars = fetch_mins(pro, ts_code, day, freq)
    if len(bars) < 10:
        p.notes.append(f"{day} 分钟线数据不足（{len(bars)} 根），无法做分时分析")
        return p

    p.day_open = bars[0]["open"]
    p.day_high = max(b["high"] for b in bars)
    p.day_low = min(b["low"] for b in bars)
    p.day_close = bars[-1]["close"]
    p.vwap_day = round(_vwap(bars), 3)

    p.time_slots = _slot_stats(bars)
    p.metrics = {
        "bars": len(bars), "vwap": round(p.vwap_day, 3),
        "day_range_pct": round((p.day_high / p.day_low - 1) * 100, 2) if p.day_low else 0,
        "close_vs_vwap_pct": round((p.day_close / p.vwap_day - 1) * 100, 2) if p.vwap_day else 0,
        "amp_pct": round((p.day_high - p.day_low) / p.day_low * 100, 2) if p.day_low else 0,
    }

    # 若未传入日线买区，用当日结构推导
    if not (buy_low and buy_high):
        # 以 VWAP 与日内低点之间为回踩买区
        lo = max(p.day_low, p.vwap_day * 0.98)
        hi = p.vwap_day * 1.005
        buy_low, buy_high = round(lo, 2), round(hi, 2)
        p.notes.append("未提供日线买区，采用当日 VWAP 与日内低点推导回踩买区")
    p.buy_low, p.buy_high = buy_low, buy_high

    # ---------- 识别分时信号 ----------
    signals: list[dict] = []

    # 信号1：回踩买区不破（价格进入买区后止跌，随后回升）
    for i in range(len(bars)):
        b = bars[i]
        if b["low"] <= p.buy_high and b["low"] >= p.buy_low * 0.98:
            # 找后续是否有回升确认
            tail = bars[i + 1:i + 4]
            if tail and tail[-1]["close"] > b["close"]:
                signals.append({
                    "type": "回踩支撑不破", "time": b["hm"],
                    "price": round(b["low"], 2),
                    "confirm": f"其后{len(tail)}根K线收盘回升至 {round(tail[-1]['close'],2)}",
                    "priority": 1,
                })
                break

    # 信号2：站上 VWAP 且回踩不破
    above_start = None
    for i in range(len(bars)):
        if bars[i]["close"] > p.vwap_day:
            above_start = i
            break
    if above_start is not None and above_start < len(bars) - 2:
        pull = [b for b in bars[above_start + 1:above_start + 5]
                if b["low"] <= p.vwap_day]
        if pull and bars[min(above_start + 5, len(bars) - 1)]["close"] > p.vwap_day:
            signals.append({
                "type": "站上VWAP回踩不破", "time": bars[above_start]["hm"],
                "price": round(p.vwap_day, 2),
                "confirm": f"{bars[above_start]['hm']} 首次收盘站上 VWAP "
                           f"{round(p.vwap_day,2)}，回踩未破",
                "priority": 2,
            })

    # 信号3：放量突破日内前高
    if len(bars) > 12:
        early_high = max(b["high"] for b in bars[:12])
        avg_v = sum(b["vol"] for b in bars[:12]) / 12
        for i in range(12, len(bars)):
            if bars[i]["close"] > early_high and bars[i]["vol"] > avg_v * 1.3:
                signals.append({
                    "type": "放量突破日内前高", "time": bars[i]["hm"],
                    "price": round(early_high, 2),
                    "confirm": f"突破早盘高点 {round(early_high,2)}，"
                               f"量能 {bars[i]['vol']/avg_v:.1f}× 早盘均量",
                    "priority": 3,
                })
                break

    signals.sort(key=lambda s: s["priority"])
    p.signals = signals

    # ---------- 日内止损 ----------
    # 参考位：VWAP 下方 2% 与日内低点，取更高者（更早止损）
    p.intraday_stop = round(max(p.vwap_day * 0.98, p.day_low * 0.99), 2)
    if day_stop:
        p.notes.append(f"日线止损 {day_stop} 为最后防线；日内止损 {p.intraday_stop} 更早触发")

    # ---------- 动作脚本 ----------
    sc = []
    sc.append(f"【09:25 集合竞价】看开盘位置：低于 {p.buy_low} 可挂单；"
              f"高于 {round(p.buy_high*1.03,2)} 则当日放弃（追高不做）")
    sc.append(f"【09:30-10:00】观察首 30 分钟量能：约占全天 "
              f"{next((s['vol_pct'] for s in p.time_slots if s['slot']=='09:30-10:00'), 0)}% 为常态")
    if signals:
        s0 = signals[0]
        sc.append(f"【触发买点】若出现「{s0['type']}」（参考 {s0['time']} @ "
                  f"{s0['price']}）→ 买入首笔（总计划仓位 50%）")
    else:
        sc.append(f"【触发买点】未识别到明确信号，改为：价格进入 "
                  f"{p.buy_low}~{p.buy_high} 且缩量止跌时买入")
    sc.append(f"【加仓/突破】放量突破 {round(p.day_high,2)} 且量能>1.3倍 → "
              f"加仓（累计不超过 80%）")
    sc.append(f"【日内止损】跌破 {p.intraday_stop}（VWAP下方2%）且15分钟不收回 → 减半仓")
    sc.append(f"【最后防线】跌破日线止损 {day_stop or '见日线方案'} → 全部止损")
    sc.append("【尾盘兜底】14:30-14:50 若仍在买区内且无破位 → 补齐剩余仓位")
    sc.append("【禁止事项】不在涨停价挂单、不在 09:35 前抢单、不因盘中拉升追高")
    p.action_script = sc

    return p


def calibrate(ts_code: str, day: str, freq: str = "5min",
              buy_low: float = 0.0, buy_high: float = 0.0,
              day_stop: float = 0.0) -> dict:
    """用当日真实分时数据回看：如果按本方案执行，成交价会落在哪。

    ★ 应传入日线买区（buy_low/buy_high），否则本模块会自行推导买区，
      可能导致「当日未触及推导买区 → 无信号」的假阴性。
    这是「事后校准」而非「前瞻验证」——用来检验信号识别的合理性。
    """
    p = build_plan(ts_code, day, freq=freq, buy_low=buy_low,
                   buy_high=buy_high, day_stop=day_stop)
    base = {
        "ts_code": ts_code, "day": day, "freq": freq,
        "day_low": p.day_low, "day_high": p.day_high, "day_close": p.day_close,
        "vwap": p.vwap_day,
        "buy_zone": [p.buy_low, p.buy_high],
        "day_stop": day_stop,
    }
    if not p.signals:
        return {**base, "signals": 0,
                "note": ("当日无信号触发（全天未进入买区 / 未放量突破 / 未站上VWAP）。"
                         "若买区是自行推导的，请传入日线买区后重试。")}
    fills = [{"signal": s["type"], "time": s["time"], "price": s["price"]}
             for s in p.signals]
    # 买点质量：信号价相对日内最低价的溢价（越小越好）
    prem = [round((f["price"] / p.day_low - 1) * 100, 2) for f in fills] if p.day_low else []
    close_gain = [round((p.day_close / f["price"] - 1) * 100, 2) for f in fills]
    return {
        **base, "signals": len(p.signals), "fills": fills,
        "avg_premium_vs_low_pct": round(sum(prem) / len(prem), 2) if prem else None,
        "close_vs_fill_pct": close_gain,
        "note": "若全部信号都在其触发价成交，实际成交价如上；"
                "avg_premium_vs_low_pct 衡量买点相对日内最低价的溢价（越小越优）；"
                "close_vs_fill_pct 为当日收盘相对成交价的浮盈（正=当日即盈利）",
    }


def main() -> int:
    """CLI：算分时方案（`--codes` 必填）；`--calibrate` 改为事后校准模式。

    `--low/--high/--stop` 可传入日线买区，用于把分时信号对到具体价位。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--codes", required=True)
    ap.add_argument("--freq", default="5min", choices=["1min", "5min", "15min", "30min", "60min"])
    ap.add_argument("--low", type=float, default=0.0)
    ap.add_argument("--high", type=float, default=0.0)
    ap.add_argument("--stop", type=float, default=0.0)
    ap.add_argument("--calibrate", action="store_true")
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    args.date, _src = resolve_trade_date(args.date)

    pro = _pro()
    try:
        nb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        nm = {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        nm = {}

    out = {}
    for code in [c.strip() for c in args.codes.split(",")]:
        if args.calibrate:
            r = calibrate(code, args.date, args.freq,
                          buy_low=args.low, buy_high=args.high, day_stop=args.stop)
            out[code] = r
            print(f"\n===== {nm.get(code, code)} ({code}) 分时校准 =====", file=sys.stderr)
            print(f"   日内 开? 高{r.get('day_high')} 低{r.get('day_low')} "
                  f"收{r.get('day_close')} VWAP{r.get('vwap')}", file=sys.stderr)
            print(f"   买区 {r.get('buy_zone')}", file=sys.stderr)
            for f in r.get("fills", []):
                print(f"   ★ {f['time']} {f['signal']} @ {f['price']}", file=sys.stderr)
            if r.get("avg_premium_vs_low_pct") is not None:
                print(f"   相对日内最低价溢价 {r['avg_premium_vs_low_pct']}%；"
                      f"当日收盘相对成交价 {r.get('close_vs_fill_pct')}%", file=sys.stderr)
            if not r.get("fills"):
                print(f"   ⚠ {r.get('note')}", file=sys.stderr)
        else:
            p = build_plan(code, args.date, name=nm.get(code, code), freq=args.freq,
                           buy_low=args.low, buy_high=args.high, day_stop=args.stop)
            out[code] = p.to_dict()
            print(f"\n===== {p.name} ({code}) {p.freq} =====", file=sys.stderr)
            print(f"   开{p.day_open} 高{p.day_high} 低{p.day_low} 收{p.day_close} "
                  f"VWAP{p.vwap_day} 振幅{p.metrics.get('amp_pct')}%", file=sys.stderr)
            for s in p.signals:
                print(f"   ★ {s['time']} {s['type']} @{s['price']} — {s['confirm']}",
                      file=sys.stderr)
            for a in p.action_script:
                print(f"     {a}", file=sys.stderr)

    pth = INTRADAY_DIR / f"intraday_{args.date}.json"
    pth.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"\n[intraday] → {pth}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
