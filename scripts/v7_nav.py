#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按日 mark-to-market 计算 v7 的净值曲线与**真实净值回撤**（区别于逐笔已实现回撤）。

为什么需要它
------------
`topdown_v9.py` 的最大回撤是**逐笔累乘**算的：`curve.append(curve[-1]*(1+ret))`。
它只在「平仓那一刻」记账，**持仓期的浮亏完全不可见**。2026-12-04 审计发现：
对外报的 13.12%（修复后 15.76%）是「已实现回撤」，而实盘账户看到的是净值回撤 ——
两者可以差一倍以上（旧文档自己记过：已实现 42.69% vs 自助法 p95 62.7%）。

本脚本用**日频估值**重建：
  · 持仓日：`close(d) / close(d-1) - 1`（入场日按买入价起算，出场日按卖出价结算）；
  · 空仓日：0（满仓单标的，空仓即现金）；
  · 停牌/缺价：沿用前值（0 收益），不插值。
输出净值序列、净值最大回撤、已实现回撤（对照）、年化、Calmar。

用法
----
    python scripts/v7_nav.py                                  # 用现行基准产物
    python scripts/v7_nav.py --src reports/xxx.json --json
    python scripts/v7_nav.py --src reports/xxx.json --out reports/v7_nav.json

退出码：0 正常；2 输入缺失。
"""
from __future__ import annotations

import argparse
import json
from math import isfinite, sqrt
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
DEFAULT_SRC = ROOT / "reports" / "v7_base_latest.json"


def _load_mkt(cache: Path) -> dict:
    return pickle.loads(cache.read_bytes())


def build_nav(trades: list[dict], mkt: dict, *, open_positions=(), cost_pct=0.0,
              start=None, end=None, curve_decimals=6) -> dict:
    """一仓、次日开盘成交。未平仓在最后交易日按收盘估值，仅扣入场成本。"""
    entries, exits = {}, {}
    realized_factors = []
    def register(table, day, value):
        if day in table:
            raise ValueError(f"{day} 出现多笔同方向成交，日净值仅支持单仓")
        table[day] = value

    for t in trades:
        code, din, dout = t["c"], t["d"], t["x"]
        if dout < din:
            raise ValueError(f"{code} 卖出日早于买入日")
        pin = float(t["entry_px"])
        pout = float(t.get("exit_px") or pin * (1 + t["ret"] / 100))
        realized_factors.append(pout / pin)
        register(entries, din, (code, pin))
        register(exits, dout, (code, pout, din))
    for lot in open_positions:
        register(entries, lot["d"], (lot["c"], float(lot["entry_px"])))
    if not entries and not (start and end):
        return {"error": "回测区间及成交均为空"}
    start = start or min(entries)
    end = end or max([*entries, *exits, *(lot["mark_date"] for lot in open_positions)])
    days = sorted(d for d in mkt if start <= d <= end)
    if not days:
        return {"error": "区间内无交易日"}
    if not 0 <= cost_pct < 100:
        raise ValueError("往返成本必须在 [0,100) 内")
    side_factor = sqrt(1 - cost_pct / 100)
    code, basis = None, None
    gross, net, flat = [], [], 0
    for day in days:
        leg, fills = 1., 0
        exit_ = exits.get(day)
        entry = entries.get(day)
        if not code and not entry and not exit_:
            flat += 1
        if exit_ and exit_[2] != day:
            if code != exit_[0]:
                raise ValueError(f"{day} 卖出与持仓不匹配")
            leg *= exit_[1] / basis
            code, basis = None, None
            fills += 1
        if entry:
            if code:
                raise ValueError(f"{day} 未释放仓位又发生买入")
            code, basis = entry
            fills += 1
        if code:
            # 兼容旧产物中买入当天按期末收盘结算的记录。
            close = (exit_[1] if exit_ and exit_[2] == day
                     else (mkt[day].get(code) or {}).get("close"))
            if close is None or not isfinite(close) or close <= 0:
                close = basis
            leg *= close / basis
            basis = close
            if exit_ and exit_[2] == day:
                fills += 1
                code, basis = None, None
        gross.append(leg)
        net.append(leg * side_factor ** fills)

    def drawdown(curve):
        peak = np.maximum.accumulate(np.r_[1., curve])[1:]
        return float(max(1 - curve / peak, default=0.))

    nav, net_nav = np.cumprod(gross), np.cumprod(net)
    mdd, net_dd = drawdown(nav), drawdown(net_nav)
    realized = np.cumprod(realized_factors)
    realized_dd = drawdown(realized)
    net_trades = sorted(factor * side_factor**2 for factor in realized_factors)
    years = len(days) / 244.
    ann = nav[-1] ** (1 / years) - 1
    by_year = {}
    for day, factor in zip(days, net):
        year = day[:4]
        by_year[year] = by_year.get(year, 1.) * factor
    return {
        "n_days": len(days), "start": days[0], "end": days[-1],
        "nav_final": round(float(nav[-1]), 6), "cum_pct": round((nav[-1]-1)*100, 2),
        "net_cum_pct": round((net_nav[-1]-1)*100, 2), "cost_roundtrip_pct": cost_pct,
        "mdd_nav_pct": round(mdd*100, 2), "mdd_net_nav_pct": round(net_dd*100, 2),
        "mdd_realized_pct": round(realized_dd*100, 2),
        "mdd_ratio": round(mdd / realized_dd, 2) if realized_dd else None,
        "ann_pct": round(ann*100, 2), "calmar_nav": round(ann/mdd, 2) if mdd else None,
        "flat_day_pct": round(100*flat/len(days), 1), "worst_day_pct": round((min(gross)-1)*100, 2),
        "net_by_year_pct": {y: round((f-1)*100, 2) for y, f in by_year.items()},
        "closed_net_median_pct": round((np.median(net_trades)-1)*100, 4) if net_trades else None,
        "closed_net_win_pct": round(100*sum(f > 1 for f in net_trades)/len(net_trades), 2) if net_trades else None,
        "closed_net_drop_best_pct": {str(k): round((np.prod(net_trades[:-k])-1)*100, 2)
                                     for k in (1, 3, 5, 10) if len(net_trades) > k},
        "nav": (nav if curve_decimals is None else np.round(nav, curve_decimals)).tolist(),
        "net_nav": (net_nav if curve_decimals is None else np.round(net_nav, curve_decimals)).tolist(),
        "days": days,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 日频净值与净值回撤")
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--cache", default=None)
    ap.add_argument("--out", default=str(ROOT / "reports" / "v7_nav.json"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    src = Path(a.src)
    if not src.is_absolute():
        # 2026-12-04 修（WorkBuddy 引入后实测）：相对路径直接 relative_to(ROOT) 会抛
        # ValueError（不是 ROOT 的子孙），默认用法 `python scripts/v7_nav.py` 直接崩。
        src = (ROOT / src) if not (Path.cwd() / src).exists() else (Path.cwd() / src)
    if not src.exists():
        print(f"[nav] 找不到 {src}", file=sys.stderr)
        return 2
    d = json.loads(src.read_text(encoding="utf-8"))
    sys.path.insert(0, str(ROOT))
    from config.fees import report_roundtrip_pct
    meta = d.get("meta") or {}
    cache = Path(a.cache or meta.get("cache") or CACHE)
    res = build_nav(d.get("trades") or [], _load_mkt(cache if cache.is_absolute() else ROOT / cache),
                    open_positions=d.get("open_positions") or [], cost_pct=report_roundtrip_pct(d) or 0,
                    start=meta.get("start"), end=meta.get("end"))
    if res.get("error"):
        print(f"[nav] {res['error']}", file=sys.stderr)
        return 2
    try:
        res["src"] = str(src.resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        res["src"] = str(src)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k not in ("nav", "net_nav", "days")},
                         ensure_ascii=False, indent=1))
        return 0
    print(f"【v7 净值回撤 · {res['start']}~{res['end']}，{res['n_days']} 个交易日】")
    print(f"  累计        {res['cum_pct']:+.2f}%")
    print(f"  年化        {res['ann_pct']:+.2f}%")
    print(f"  成本后累计 {res['net_cum_pct']:+.2f}% / 成本后最大回撤 {res['mdd_net_nav_pct']:.2f}%")
    print(f"  已实现回撤   {res['mdd_realized_pct']:.2f}%   ← 旧口径/内核输出")
    print(f"  倍率        {res['mdd_ratio']}×   最差单日 {res['worst_day_pct']:.2f}%"
          f"   空仓日占比 {res['flat_day_pct']:.1f}%")
    print(f"  Calmar(净值) {res['calmar_nav']}")
    print(f"\n产物：{a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
