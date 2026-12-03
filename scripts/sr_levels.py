#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""支撑/压力位阶计算器（收盘口径，可复现）。

用途
----
给定股票或 ETF 代码，输出**可执行的位阶表**：上方压力 R1/R2/R3、下方支撑 S1/S2/S3，
以及「赔率 = S1 距离 ÷ R1 距离」。用于人工盘前复核，**不参与 v7 选股决策**。

口径（全部 PIT 安全，仅用当日及之前的 K 线）
------------------------------------------
1. **摆动极值**：前后各 `--swing` 日（默认 3）的局部最高/最低价。
2. **均线**：MA5 / MA10 / MA20 / MA30 / MA60 简单移动平均。
3. **成交密集区**：近 `--lookback` 日（默认 60）按收盘价分 `--bins` 档（默认 30）
   累加成交额，取权重最高的 3 档 —— 代表筹码成本集中带。
4. **未回补缺口**：近 `--gap-lookback` 日（默认 25）内未回补的跳空区间。

输出
----
默认写 `artifacts/sr_levels_<最新交易日>.json`，同时在 stdout 打印摘要。

⚠ 使用边界（实证结论，勿越界）
------------------------------
· 位阶是**概率性参考区域**，不是精确点位，也不是「到点必反转」。
· **赔率只用于人工否决「明显不划算的位置」（rr < 0.5 提高警惕），不可用作选股闸门。**
  2026-12-02 在 v7 链路实测 11 组：任何形式的「rr ≥ X 才买」全部劣于基线
  （rr≥1.5 换下一只 +67.04%、当日空仓 +7.13%，基线 +770.52%）；rr 与收益
  Spearman ρ=0.045（p=0.647）**无单调关系**。详见 `reports/rr_gate_backtest_20261202.html`。
  机制：v7 买「涨>6% + 上穿 MA7」，分子（上方空间）天然小、分母（下方空间）天然大
  ⇒ **低赔率是突破型买点的结构性产物**，「刚突破」与「高赔率」在定义上互斥。

用法
----
    E:/anaconda3/python.exe scripts/sr_levels.py
    E:/anaconda3/python.exe scripts/sr_levels.py --codes 002916.SZ,600584.SH
    E:/anaconda3/python.exe scripts/sr_levels.py --codes 159516.SZ --lookback 120
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import resolve_trade_date, tushare_token  # noqa: E402

#: 默认观察池：2026-12-02 会话中的七只标的（六只个股 + 一只 ETF）
DEFAULT_CODES = ("002916.SZ,600584.SH,002463.SZ,002947.SZ,603893.SH,603198.SH,159516.SZ")

#: ETF 走 `fund_daily`，个股走 `daily`（字段名一致，close/amount/high/low 通用）
ETF_PREFIX = ("15", "51", "56", "58", "16", "50", "52", "159")


def _is_etf(code: str) -> bool:
    return code.split(".")[0].startswith(ETF_PREFIX)


def fetch(pro, code: str, start: str, end: str) -> pd.DataFrame | None:
    """取日线。ETF 用 fund_daily，个股用 daily；返回按日期升序的 DataFrame。"""
    fn = pro.fund_daily if _is_etf(code) else pro.daily
    df = fn(ts_code=code, start_date=start, end_date=end)
    if df is None or df.empty:
        return None
    df = df.sort_values("trade_date").reset_index(drop=True)
    for c in ("open", "high", "low", "close", "vol", "amount"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def swing_points(df: pd.DataFrame, win: int = 3) -> tuple[list, list]:
    """局部极值。返回 (摆动高点, 摆动低点)，元素为 (日期, 价格)。"""
    highs, lows = [], []
    h, low = df["high"].values, df["low"].values
    n = len(df)
    for i in range(win, n - win):
        seg_h = h[i - win:i + win + 1]
        seg_l = low[i - win:i + win + 1]
        if h[i] == seg_h.max() and seg_h.max() > max(h[i - 1], h[i + 1]):
            highs.append((df["trade_date"].iloc[i], float(h[i])))
        if low[i] == seg_l.min() and seg_l.min() < min(low[i - 1], low[i + 1]):
            lows.append((df["trade_date"].iloc[i], float(low[i])))
    return highs, lows


def volume_profile(df: pd.DataFrame, bins: int = 30) -> list[tuple[float, float]]:
    """按收盘价分箱累加成交额，返回权重最高的 3 档 [(价格中枢, 占比)]。"""
    lo, hi = df["low"].min(), df["high"].max()
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return []
    edges = np.linspace(lo, hi, bins + 1)
    mid = (edges[:-1] + edges[1:]) / 2
    idx = np.clip(np.digitize(df["close"].values, edges) - 1, 0, bins - 1)
    amt = np.zeros(bins)
    for k, v in zip(idx, df["amount"].values):
        if np.isfinite(v):
            amt[k] += v
    total = amt.sum()
    if total <= 0:
        return []
    order = np.argsort(amt)[::-1][:3]
    return [(float(mid[k]), float(amt[k] / total)) for k in order]


def gaps(df: pd.DataFrame) -> list[tuple[str, float, float, str]]:
    """未回补的跳空缺口 [(日期, 下沿, 上沿, 方向)]。"""
    out = []
    for i in range(1, len(df)):
        prev_h, prev_l = df["high"].iloc[i - 1], df["low"].iloc[i - 1]
        cur_h, cur_l = df["high"].iloc[i], df["low"].iloc[i]
        if not all(np.isfinite([prev_h, prev_l, cur_h, cur_l])):
            continue
        if cur_l > prev_h:
            out.append((df["trade_date"].iloc[i], float(prev_h), float(cur_l), "向上"))
        elif cur_h < prev_l:
            out.append((df["trade_date"].iloc[i], float(cur_h), float(prev_l), "向下"))
    return out


def analyse(pro, code: str, name: str, a) -> dict:
    """单标的位阶分析。"""
    df = fetch(pro, code, a.start, a.end)
    if df is None or len(df) < 30:
        return {"code": code, "name": name, "error": "数据不足 30 根日线"}

    last = df.iloc[-1]
    px = float(last["close"])
    ma = {p: round(float(df["close"].tail(p).mean()), 4)
          for p in (5, 10, 20, 30, 60) if len(df) >= p}

    highs, lows = swing_points(df, a.swing)
    res = sorted([x for x in highs if x[1] > px * 1.002], key=lambda x: x[1])[:3]
    sup = sorted([x for x in lows if x[1] < px * 0.998], key=lambda x: -x[1])[:3]
    vp = volume_profile(df.tail(a.lookback), a.bins)
    gp = gaps(df.tail(a.gap_lookback))

    # 近端位阶：在「今日高低 / 近 5 日 / 均线 / 近 20 日」中，取**离现价最近**的那一档。
    # ⚠ 两个易错点（2026-12-02 修正）：
    #   1) 摆动极值要求「前后各 N 日」都有数据，**永远取不到最近几日** ⇒ 近端必须用即时锚点。
    #   2) 不能无条件把「今日最低」当 S1：今日低开（如迎驾 12-02 低开至 41.75、收 44.38）时，
    #      当日低点只是反转起点，离现价 6% 以上，远不如 MA20/MA30 的 43.43 有实战意义。
    #      ⇒ 必须把均线纳入候选，取「低于现价者中的最大值」= 最近的一道支撑。
    _mas = list(ma.values())
    _sup_pool = [float(last["low"]), float(df["low"].tail(5).min()),
                 float(df["low"].tail(20).min())] + _mas
    _res_pool = [float(last["high"]), float(df["high"].tail(5).max()),
                 float(df["high"].tail(20).max())] + _mas
    _sup_ok = [v for v in _sup_pool if np.isfinite(v) and v < px * 0.999]
    _res_ok = [v for v in _res_pool if np.isfinite(v) and v > px * 1.001]
    s1 = max(_sup_ok) if _sup_ok else None
    r1 = min(_res_ok) if _res_ok else None

    # R1 兜底：收在当日最高（如涨停封板）时上方无既有参照，用 1×ATR20 外推空间
    atr = None
    if len(df) >= 21:
        _tr = pd.concat([
            (df["high"] - df["low"]).tail(21),
            (df["high"] - df["close"].shift(1)).abs().tail(21),
            (df["low"] - df["close"].shift(1)).abs().tail(21),
        ], axis=1).max(axis=1)
        atr = float(_tr.mean())
        if r1 is None and atr > 0:
            r1 = px + atr

    # 赔率 = 上行空间 ÷ 下行空间（reward / risk）
    # 口径与回测 `topdown_v9._rr_tech` 一致：**价格绝对差之比** (R1−C)/(C−S1)，不是百分比之比。
    # ⚠ 只是人工参考，不可作选股闸门 —— 见模块 docstring 的实证结论
    odds = None
    if r1 and s1 and r1 > px > s1:
        odds = round((r1 - px) / (px - s1), 2)

    return {
        "code": code, "name": name, "date": str(last["trade_date"]),
        "close": px, "open": float(last["open"]), "high": float(last["high"]),
        "low": float(last["low"]),
        "pre_close": float(last["pre_close"]) if "pre_close" in last else None,
        "pct_chg": float(last["pct_chg"]) if "pct_chg" in last else None,
        "amount_yi": round(float(last["amount"]) / 1e5, 2) if pd.notna(last.get("amount")) else None,
        "ma": ma,
        "high20": float(df["high"].tail(20).max()),
        "low20": float(df["low"].tail(20).min()),
        "high_lookback": float(df["high"].tail(a.lookback).max()),
        "low_lookback": float(df["low"].tail(a.lookback).min()),
        "near": {
            "r1": round(r1, 4) if r1 else None,
            "r1_pct": round((r1 - px) / px * 100, 2) if r1 else None,
            "s1": round(s1, 4) if s1 else None,
            "s1_pct": round((px - s1) / px * 100, 2) if s1 else None,
        },
        "atr20": round(atr, 4) if atr else None,
        "resistance": [{"date": d, "px": v, "pct": round((v / px - 1) * 100, 2)} for d, v in res],
        "support": [{"date": d, "px": v, "pct": round((px / v - 1) * 100, 2)} for d, v in sup],
        "volume_pockets": [{"px": round(p, 4), "weight": round(w, 4)} for p, w in vp],
        "gaps": [{"date": d, "low": a_, "high": b_, "dir": t} for d, a_, b_, t in gp],
        "odds": odds,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="支撑/压力位阶计算器（收盘口径）")
    ap.add_argument("--codes", default=DEFAULT_CODES, help="逗号分隔代码，如 002916.SZ,159516.SZ")
    # ⚠ 纪律 13：**禁止在 argparse 默认值里写死日期**。默认全部走
    #   `resolve_trade_date(None)`（最近已完成交易日），回退失败则 fail-closed 报错。
    ap.add_argument("--start", default="", help="起始日 YYYYMMDD；默认 = 结束日前推 180 自然日")
    ap.add_argument("--end", default="", help="结束日 YYYYMMDD；默认 = 最近已完成交易日")
    ap.add_argument("--lookback", type=int, default=60, help="成交密集区回看天数")
    ap.add_argument("--bins", type=int, default=30, help="成交密集区分箱数")
    ap.add_argument("--swing", type=int, default=3, help="摆动极值窗口（前后各 N 日）")
    ap.add_argument("--gap-lookback", type=int, default=25, help="缺口回看天数")
    ap.add_argument("--out", default="", help="输出 JSON 路径；默认 artifacts/sr_levels_<日期>.json")
    a = ap.parse_args()

    # 日期解析：默认「最近已完成交易日」，回退失败 fail-closed（绝不静默用旧日期）
    if not a.end:
        a.end, _src = resolve_trade_date(None)
    if not a.start:
        try:
            _d = datetime.strptime(a.end, "%Y%m%d")
        except ValueError:
            print(f"[参数错误] --start/--end 需为 YYYYMMDD，收到 start={a.start!r} end={a.end!r}",
                  file=sys.stderr)
            return 2
        a.start = (_d - timedelta(days=180)).strftime("%Y%m%d")
    for _k in ("start", "end"):
        try:
            datetime.strptime(getattr(a, _k), "%Y%m%d")
        except ValueError:
            print(f"[参数错误] --{_k} 需为 YYYYMMDD，收到 {getattr(a, _k)!r}", file=sys.stderr)
            return 2
    print(f"[窗口] {a.start} ~ {a.end}", file=sys.stderr)

    import tushare as ts
    pro = ts.pro_api(tushare_token())

    codes = [c.strip().upper() for c in a.codes.split(",") if c.strip()]
    results = {}
    for code in codes:
        try:
            r = analyse(pro, code, code, a)
        except Exception as e:  # noqa: BLE001
            r = {"code": code, "error": f"{type(e).__name__}: {e}"}
        results[code] = r

    latest = max((r.get("date") or "" for r in results.values() if "error" not in r), default="unknown")
    out = Path(a.out) if a.out else ROOT / "artifacts" / f"sr_levels_{latest}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    for code, r in results.items():
        if "error" in r:
            print(f"\n===== {code}: {r['error']}")
            continue
        print(f"\n===== {r['name']}  收盘 {r['close']} ({r['pct_chg']:+.2f}%)  额 {r['amount_yi']}亿")
        print("  均线: " + "  ".join(f"MA{p}={v}" for p, v in r["ma"].items()))
        n = r["near"]
        print(f"  近端 R1={n['r1']} (+{n['r1_pct']}%)   S1={n['s1']} (−{n['s1_pct']}%)")
        print("  结构压力: " + ("; ".join(f"{x['px']}({x['date'][4:]}, +{x['pct']}%)" for x in r["resistance"]) or "—"))
        print("  结构支撑: " + ("; ".join(f"{x['px']}({x['date'][4:]}, −{x['pct']}%)" for x in r["support"]) or "—"))
        print("  密集区: " + ("; ".join(f"{x['px']}({x['weight']*100:.1f}%)" for x in r["volume_pockets"]) or "—"))
        print(f"  赔率(上行/下行): {r['odds']}  ← 仅人工参考，不可作选股闸门")
    print(f"\n[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
