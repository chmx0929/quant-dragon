#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""09:25 竞价与买入资格复核。

按上一交易日正式归档核对开盘条件。角色单仓禁止换仓，切换日不读旧单。
指定 --code 只查看行情。集合竞价涨幅门由 config.AUCTION_FILTER 控制。
输出：reports/auction_check.json
"""
from __future__ import annotations
import argparse, json, sys
from datetime import datetime
from decimal import Decimal
from math import isfinite
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports" / "auction_check.json"
from config import v7 as V7  # noqa: E402  阈值单一源
from engine.v7_execution import high_open_cutoff
from engine.v7_universe import eligible, load_master
from engine.v7_limits import halted_at
from online.p01.exit_v7 import _atomic_json
TH = float(V7.AUCTION_MAX_GAIN_PCT)      # 竞价内涨幅上限（%），与回测同一常量
FILTER_ON = bool(int(getattr(V7, "AUCTION_FILTER", 1)))


def opening_checks(pro, code, day, signal_day):
    cal = pro.trade_cal(exchange="SSE", start_date=day, end_date=day)
    if cal.empty or not int(cal.iloc[0]["is_open"]):
        return "skip", "当日非交易日"
    if signal_day is not None and str(cal.iloc[0]["pretrade_date"]) != signal_day:
        return "skip", "信号日期不对应上一交易日"
    if not eligible(load_master(day), code, day):
        return "skip", "买入日主板、上市或风险资格不符"
    halts = pro.suspend_d(ts_code=code, trade_date=day, suspend_type="S",
                          fields="ts_code,trade_date,suspend_type,suspend_timing")
    if halts is None:
        return "pending", "买入日停牌状态未就绪"
    if not halts.empty:
        if set(halts["trade_date"].astype(str)) != {day} or set(halts["ts_code"]) != {code}:
            return "pending", "停牌记录日期或证券不匹配"
        if halted_at(halts[halts["suspend_type"] == "S"]["suspend_timing"].fillna("").tolist(), "09:30"):
            return "skip", "买入日开盘停牌"
    # stock_st 当日上午 09:20 更新；空返回不能作为全市场无人被 ST 的证据。
    frame = pro.stock_st(trade_date=day, fields="trade_date,ts_code")
    if frame is None or frame.empty or set(frame["trade_date"].astype(str)) != {day} or len(frame) >= 1000:
        return "pending", "买入日风险警示名单不完整"
    if code in set(frame["ts_code"]):
        return "skip", "买入日风险警示名单命中"
    return "", ""


def archived_candidate(day, now):
    """读取盘前可见的最新生产快照；旧快照和单独选股产物只能用于行情观察。"""
    from config import roles_online
    if roles_online.active(now.strftime("%Y%m%d")):
        if not roles_online.active(day):
            return "", "quote_only", []
        from online.p01.roles_run import morning
        payload, _ = morning(dict(day=now.strftime("%Y%m%d"), previous=day), ROOT)
        plan = payload["context"]["entry_plan"]
        return (plan["buy_code"] or "", "buy" if plan["buy_code"] else "quote_only", [])
    cutoff = min(now, now.replace(hour=9, minute=25, second=0, microsecond=0))
    directory = ROOT / "data/live/v7"
    latest = None
    last_time = None
    for path in sorted(directory.glob(f"pick_{day}_*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row.get("system") != "v7" or row.get("date") != day:
            continue
        stamp = datetime.fromisoformat(row["generated_at"])
        if stamp <= cutoff and (last_time is None or stamp >= last_time):
            latest, last_time = row, stamp
    if latest is not None:
        picks = latest.get("candidates") or []
        first = picks[0]["code"] if picks else ""
        plan = (latest.get("context") or {}).get("entry_plan") or {}
        mode = plan.get("mode")
        if first and plan.get("buy_code") == first and mode in ("buy", "rotate"):
            if mode != "rotate" or plan.get("sell_codes"):
                return first, mode, plan.get("sell_codes", [])
        return first, "quote_only", []
    raw = ROOT / "reports/pick_v7.json"
    if raw.exists():
        row = json.loads(raw.read_text(encoding="utf-8"))
        picks = row.get("candidates") or []
        if row.get("date") == day and picks:
            return picks[0]["code"], "quote_only", []
    return "", "quote_only", []


def _stop(day, code, status, reason):
    """非买入结果也须原子覆盖，防止沿用上次检查通过的旧报价。"""
    _atomic_json(OUT, {"date": day, "code": code, "verdict": status, "reason": reason})
    print(f"{code} {reason}")
    return 2 if status == "pending" else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="")
    ap.add_argument("--threshold", type=float, default=TH,
                    help=f"竞价内涨幅上限（%%），默认取 config.AUCTION_MAX_GAIN_PCT={TH:g}")
    a = ap.parse_args()
    from scripts.backtest_ab_tx import _pro
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    d = now.strftime("%Y%m%d")
    code, mode, sell_codes = a.code, "quote_only", []
    try:
        pro = _pro()
        cal = pro.trade_cal(exchange="SSE", start_date=d, end_date=d)
        if cal is None or len(cal) != 1 or str(cal.iloc[0].get("cal_date", d)) != d:
            status, reason = "pending", "交易日历缺失或日期不符"
        elif not int(cal.iloc[0]["is_open"]):
            status, reason = "skip", "当日非交易日"
        else:
            signal_day = str(cal.iloc[0]["pretrade_date"])
            if not code:
                code, mode, sell_codes = archived_candidate(signal_day, now)
            if not "09:25" <= now.strftime("%H:%M") < "09:30":
                mode = "quote_only"
            if code:
                status, reason = opening_checks(pro, code, d, signal_day)
            else:
                status, reason = "no_candidate", "上一交易日没有可核对的候选"
        if not status:
            df = pro.stk_auction_o(trade_date=d, ts_code=code)
            limits = pro.stk_limit(trade_date=d, ts_code=code, fields="trade_date,ts_code,pre_close,up_limit,down_limit")
            if (df is None or len(df) != 1 or limits is None or len(limits) != 1
                    or str(df.iloc[0].get("trade_date")) != d
                    or str(limits.iloc[0].get("trade_date")) != d):
                status, reason = "pending", "开盘竞价或当日除权参考价未就绪"
    except Exception as exc:
        status, reason = "pending", f"开盘资格查询失败（{type(exc).__name__}）"
    if status:
        return _stop(d, code, status, reason)
    from config import roles_online
    role = roles_online.active(signal_day)
    r, band = df.iloc[0], limits.iloc[0]
    try:
        o, c = float(r["open"]), float(r["close"])
        prev, upper = float(band["pre_close"]), float(band["up_limit"])
        lower = float(band["down_limit"]) if role else None
    except (TypeError, ValueError, KeyError, OverflowError):
        return _stop(d, code, "pending", "竞价或官方价格字段缺失")
    if not all(isfinite(v) and v > 0 for v in (o, c, prev, upper)):
        return _stop(d, code, "pending", "竞价或除权参考价无效")
    auc = (c / o - 1) * 100
    # 除权日使用买入日官方参考价。整分报价恰等于门槛时也要放弃。
    gap = roles_online.ABORT_OPEN_GAP_PCT if role else V7.ABORT_OPEN_GAP_PCT
    cutoff = high_open_cutoff(prev, gap)
    high_open = Decimal(str(c)) >= cutoff
    locked = c >= upper
    if role:
        from online.p01.roles_data import regular
        from online.p01.roles_exit import opening_allowed
        if (str(r.get("ts_code")) != code or str(band.get("ts_code")) != code
                or not regular(upper, lower) or not lower <= c <= upper
                or not lower <= prev <= upper):
            return _stop(d, code, "pending", "证券或当日价格边界无法核实，暂停新增")
        allowed = opening_allowed("buy", c, prev, upper, lower, eligible=True, halted=False)
        if allowed != (not high_open and not locked):
            return _stop(d, code, "pending", "竞价检查与角色单仓开盘条件不一致")
    verdict = "skip" if high_open or locked or (FILTER_ON and auc > a.threshold) else "buy"
    if mode == "quote_only":
        verdict = "quote_only"
    elif verdict == "buy" and mode == "rotate":
        verdict = "conditional"
    res = {"date": d, "code": code, "plan_mode": mode, "sell_codes": sell_codes,
           "auctionOpen": o, "auctionClose": c,
           "auctionRet": round(auc, 3), "threshold": a.threshold,
           "filter_on": FILTER_ON, "open_gap_pct": round((c / prev - 1) * 100, 3),
           "reference_price": prev, "abort_open_above": float(cutoff),
           "high_open": high_open, "at_upper_limit": locked, "verdict": verdict}
    _atomic_json(OUT, res)
    print(f"{code} 竞价：开 {o:.2f} → 收 {c:.2f}（{auc:+.2f}%）")
    if verdict == "quote_only":
        print("仅展示竞价行情。可执行提示仅适用于盘前确认窗口内已核对的账户计划。")
    elif verdict == "conditional":
        print(f"条件换仓：{', '.join(sell_codes)} 同一开盘实际卖出释放资金后，方可按计划换入。")
    elif locked:
        print(f"结论：开盘达到当日涨停价 {upper:.2f} 元，今日放弃买入")
    elif high_open:
        print(f"结论：高开达到 {gap:g}% 放弃线，今日放弃买入")
    elif not FILTER_ON:
        print(f"竞价涨幅 {auc:+.2f}%，未触发高开放弃线。请再核对仓位、可用资金与真实成交，程序不下单。")
    elif verdict == "buy":
        print(f"结论：竞价未走强（≤{a.threshold}%）→ **按计划开盘买入**")
    else:
        print(f"结论：竞价走强 {auc:+.2f}% > {a.threshold}% → **今日放弃买入**（回测显示强竞价追买平均亏损）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
