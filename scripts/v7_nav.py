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
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
DEFAULT_SRC = ROOT / "reports" / "v7_base_latest.json"


def _load_mkt(cache: Path) -> dict:
    return pickle.loads(cache.read_bytes())


def build_nav(trades: list[dict], mkt: dict) -> dict:
    """把逐笔成交还原成日频净值。trades 需含 d(买入日)/x(卖出日)/entry_px/ret。"""
    if not trades:
        return {"error": "trades 为空"}
    rows = []
    for t in trades:
        c = t["c"]
        px_in = float(t["entry_px"])
        ret = float(t["ret"]) / 100.0
        px_out = px_in * (1 + ret)
        rows.append((str(t["d"]), str(t["x"]), c, px_in, px_out))
    rows.sort()

    all_days = sorted(d for d in mkt if rows[0][0] <= d <= rows[-1][1])
    if not all_days:
        return {"error": "区间内无交易日"}

    def close_of(d: str, code: str):
        q = (mkt.get(d) or {}).get(code) or {}
        v = q.get("close")
        return float(v) if v else None

    # 每个交易日归属：MAX_POS=1 时，一天内最多「卖 A + 买 B」各一笔。
    # ★ 2026-12-05：旧实现把当天所有持仓（含卖出那笔与买入那笔）的收益做**算术平均**，
    #   在「同日换仓」时把两笔收益混在一起（实测累计多算 32pp）。现按日内时序链式相乘：
    #   开盘卖 A（吃隔夜跳空）→ 开盘买 B（吃 A 开盘到 B 收盘）。
    ent, ext, hold = {}, {}, {}
    for (din, dout, code, pin, pout) in rows:
        if din == dout:
            ent.setdefault(din, (code, pin, pout, din, dout))
            continue
        ent.setdefault(din, (code, pin, pout, din, dout))
        ext.setdefault(dout, (code, pin, pout, din, dout))
        for d in all_days:
            if din < d < dout:
                hold.setdefault(d, (code, pin, pout, din, dout))

    rets, prev_close = [], {}
    for d in all_days:
        e = ent.get(d)
        x = ext.get(d)
        h = hold.get(d)
        r = 0.0
        if e and x and (e[0] != x[0] or e[3] != x[3]):
            c_new = close_of(d, e[0])
            pa = prev_close.get(x[0]) or x[1]
            leg1 = (x[2] / pa) if pa else 1.0          # 开盘卖：隔夜跳空
            leg2 = (c_new / e[1]) if c_new else 1.0    # 开盘买：到收盘
            r = leg1 * leg2 - 1
            if c_new:
                prev_close[e[0]] = c_new
        elif e:
            c_new = close_of(d, e[0])
            r = (c_new / e[1] - 1) if c_new else 0.0
            if c_new:
                prev_close[e[0]] = c_new
        elif x:
            pa = prev_close.get(x[0]) or x[1]
            r = (x[2] / pa - 1) if pa else 0.0
        elif h:
            c_new = close_of(d, h[0])
            pc = prev_close.get(h[0])
            r = (c_new / pc - 1) if (c_new and pc) else 0.0
            if c_new:
                prev_close[h[0]] = c_new
        rets.append(float(r))

    nav = np.cumprod(1 + np.array(rets))
    peak = np.maximum.accumulate(nav)
    dd = nav / peak - 1
    mdd = float(-dd.min()) if len(dd) else 0.0

    # 已实现回撤（逐笔，与内核同口径）作对照
    curve, cur = [], 1.0
    for t in trades:
        cur *= (1 + float(t["ret"]) / 100.0)
        curve.append(cur)
    curve = np.array(curve) if curve else np.array([1.0])
    pk = np.maximum.accumulate(curve)
    mdd_realized = float(((pk - curve) / pk).max()) if len(curve) else 0.0

    years = len(all_days) / 244.0
    ann = float(nav[-1] ** (1 / years) - 1) if years > 0 else 0.0
    return {
        "n_days": len(all_days), "start": all_days[0], "end": all_days[-1],
        "nav_final": round(float(nav[-1]), 4),
        "cum_pct": round((float(nav[-1]) - 1) * 100, 2),
        "mdd_nav_pct": round(mdd * 100, 2),
        "mdd_realized_pct": round(mdd_realized * 100, 2),
        "mdd_ratio": round(mdd / mdd_realized, 2) if mdd_realized > 0 else None,
        "ann_pct": round(ann * 100, 2),
        "calmar_nav": round(ann / mdd, 2) if mdd > 0 else None,
        "worst_day_pct": round(float(min(rets)) * 100, 2),
        "flat_day_pct": round(100 * sum(1 for r in rets if r == 0) / len(rets), 1),
        "nav": [round(float(x), 4) for x in nav],
        "days": all_days,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 日频净值与净值回撤")
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--cache", default=str(CACHE))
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
    res = build_nav(d.get("trades") or [], _load_mkt(Path(a.cache)))
    if res.get("error"):
        print(f"[nav] {res['error']}", file=sys.stderr)
        return 2
    try:
        res["src"] = str(src.resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        res["src"] = str(src)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k not in ("nav", "days")},
                         ensure_ascii=False, indent=1))
        return 0
    print(f"【v7 净值回撤 · {res['start']}~{res['end']}，{res['n_days']} 个交易日】")
    print(f"  累计        {res['cum_pct']:+.2f}%")
    print(f"  年化        {res['ann_pct']:+.2f}%")
    print(f"  净值最大回撤 {res['mdd_nav_pct']:.2f}%   ← 实盘账户会看到的")
    print(f"  已实现回撤   {res['mdd_realized_pct']:.2f}%   ← 旧口径/内核输出")
    print(f"  倍率        {res['mdd_ratio']}×   最差单日 {res['worst_day_pct']:.2f}%"
          f"   空仓日占比 {res['flat_day_pct']:.1f}%")
    print(f"  Calmar(净值) {res['calmar_nav']}")
    print(f"\n产物：{a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
