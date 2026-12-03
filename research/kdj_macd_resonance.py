# -*- coding: utf-8 -*-
"""KDJ + MACD 金叉共振：当前主板信号 + 2023 年以来前向收益。

定义（全部按**复权价**）
------------------------
- KDJ(9,3,3)：K 上穿 D（当日 K>D，前一日 K<=D）
- MACD(12,26,9)：DIF 上穿 DEA（当日 DIF>DEA，前一日 DIF<=DEA）
- 共振 = KDJ 金叉 ∧ MACD 金叉（同日）
- 多指标共振 = 共振 ∧ close>MA20 ∧ 成交额>=1.2×前5日均额 ∧ RSI14>=50
- 股票池：A 股主板（排除 300/301/688/689/8/4/920），排除当前 ST/退
- 历史：信号日 T 收盘，T+1 开盘买入，T+N 收盘卖出（N=5/10/20/60）
- 基准：上证 000001.SH 同区间收盘收益；超额 = 个股收益 - 上证收益

产物：artifacts/kdj_macd_resonance.json
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_20220104_20261112.pkl"
D1113 = Path(r"C:\Users\chmx0\.workbuddy\projects\e-quant-dragon\6216e711-2692-415b-9650-c35f196c9cb0\tool-results\mcp-tushare-daily-1794652286242-282cfe.txt")
SB = Path(r"C:\Users\chmx0\.workbuddy\projects\e-quant-dragon\6216e711-2692-415b-9650-c35f196c9cb0\tool-results\mcp-tushare-stock_basic-1794551358358-a14e79.txt")
OUT = ROOT / "artifacts" / "kdj_macd_resonance.json"


def load_json_array(p: Path):
    s = p.read_text(encoding="utf-8", errors="replace")
    return json.loads(s[s.find("["):s.rfind("]") + 1])


def is_main(code: str) -> bool:
    if code.startswith(("300", "301", "688", "689", "8", "4", "920")):
        return False
    return code.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def ema(x: np.ndarray, n: int) -> np.ndarray:
    a = 2.0 / (n + 1)
    out = np.empty_like(x, dtype=float)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def rsi14(close: np.ndarray) -> np.ndarray:
    n = len(close)
    out = np.full(n, np.nan)
    if n < 15:
        return out
    gains = np.maximum(np.diff(close), 0)
    losses = np.maximum(-np.diff(close), 0)
    ag = gains[:14].mean()
    al = losses[:14].mean()
    out[14] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(15, n):
        ag = (ag * 13 + gains[i - 1]) / 14
        al = (al * 13 + losses[i - 1]) / 14
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def adjusted_ohlc(rows: list[dict]):
    """按 close/pre_close 链式复权，返回 open/high/low/close/amount。"""
    raw_c = np.array([float(r["close"]) for r in rows])
    adj_c = np.empty_like(raw_c)
    last = None
    for i, r in enumerate(rows):
        c = float(r["close"])
        pc = float(r.get("pre_close") or c)
        last = c if last is None else last * c / pc
        adj_c[i] = last
    # ★ 必须用**同一个累计复权因子**缩放 OHLC；不能把 open 还原成原始价、
    #   close 却保留复权价（2026-11-14 首次计算的前向收益 +19%/胜率 73% 即此 bug）。
    const = raw_c[-1] / adj_c[-1] if adj_c[-1] != 0 else 1.0
    factor = adj_c / raw_c * const
    o = np.array([float(r["open"]) for r in rows]) * factor
    h = np.array([float(r["high"]) for r in rows]) * factor
    lo = np.array([float(r["low"]) for r in rows]) * factor
    c = adj_c * const
    a = np.array([float(r.get("amount") or 0) for r in rows])
    return o, h, lo, c, a


def indicators(o, h, lo, c, a):
    n = len(c)
    dif = ema(c, 12) - ema(c, 26)
    dea = ema(dif, 9)
    macd_cross = np.zeros(n, dtype=bool)
    macd_cross[1:] = (dif[1:] > dea[1:]) & (dif[:-1] <= dea[:-1])

    low9 = np.full(n, np.nan)
    high9 = np.full(n, np.nan)
    if n >= 9:
        from numpy.lib.stride_tricks import sliding_window_view
        low9[8:] = sliding_window_view(lo, 9).min(axis=1)
        high9[8:] = sliding_window_view(h, 9).max(axis=1)
    rsv = np.where(high9 > low9, (c - low9) / (high9 - low9) * 100, 50.0)
    k = np.full(n, 50.0)
    d = np.full(n, 50.0)
    for i in range(1, n):
        k[i] = 2 / 3 * k[i - 1] + 1 / 3 * rsv[i]
        d[i] = 2 / 3 * d[i - 1] + 1 / 3 * k[i]
    kdj_cross = np.zeros(n, dtype=bool)
    kdj_cross[1:] = (k[1:] > d[1:]) & (k[:-1] <= d[:-1])

    ma20 = np.full(n, np.nan)
    if n >= 20:
        ma20[19:] = np.convolve(c, np.ones(20), "valid") / 20
    amt5 = np.full(n, np.nan)
    if n >= 5:
        amt5[4:] = np.convolve(a, np.ones(5), "valid") / 5
    r = rsi14(c)
    return {"kdj_cross": kdj_cross, "macd_cross": macd_cross,
            "k": k, "d": d, "dif": dif, "dea": dea,
            "ma20": ma20, "rsi14": r, "amt5": amt5}


def stats(rets: list[float], excess: list[float]):
    if not rets:
        return {"n": 0}
    a = np.array(rets, dtype=float)
    e = np.array(excess, dtype=float)
    return {"n": len(a), "win": round(float((a > 0).mean()) * 100, 1),
            "mean": round(float(a.mean()) * 100, 2),
            "median": round(float(np.median(a)) * 100, 2),
            "p25": round(float(np.percentile(a, 25)) * 100, 2),
            "p75": round(float(np.percentile(a, 75)) * 100, 2),
            "excess_mean": round(float(e.mean()) * 100, 2) if len(e) else None,
            "excess_win": round(float((e > 0).mean()) * 100, 1) if len(e) else None}


def main() -> int:
    print("[1/4] 加载日线…", flush=True)
    mkt = pickle.loads(CACHE.read_bytes())
    days = sorted(mkt)
    d13 = {r["ts_code"]: r for r in load_json_array(D1113)}
    for c, r in d13.items():
        mkt.setdefault("20261113", {})[c] = r
    if "20261113" not in mkt:
        raise SystemExit("无 20261113 数据")
    days = sorted(mkt)
    sb = {r["ts_code"]: r for r in load_json_array(SB)}
    print(f"      {len(days)} 日 / {len(mkt[days[-1]])} 只", flush=True)

    print("[2/4] 拉上证…", flush=True)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20221201",
                          end_date="20261113").sort_values("trade_date")
    idxmap = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    idxdays = sorted(idxmap)
    idx_pos = {d: i for i, d in enumerate(idxdays)}

    print("[3/4] 计算信号…", flush=True)
    current, signals = [], []
    codes = [c for c in mkt[days[-1]]
             if is_main(c)
             and "ST" not in (sb.get(c, {}).get("name") or "")
             and "退" not in (sb.get(c, {}).get("name") or "")]
    for n, code in enumerate(codes, 1):
        rows = [mkt[d][code] for d in days if code in mkt[d]]
        if len(rows) < 80:
            continue
        # 用 days 子序列对应 rows 的日期
        rdays = [d for d in days if code in mkt[d]]
        o, h, lo, c, a = adjusted_ohlc(rows)
        ind = indicators(o, h, lo, c, a)
        last = len(c) - 1
        # 当前：最近 3 个交易日内的共振
        for off in (0, 1, 2):
            i = last - off
            if i < 25:
                continue
            if ind["kdj_cross"][i] and ind["macd_cross"][i]:
                multi = bool(c[i] > ind["ma20"][i]
                             and a[i] >= 1.2 * ind["amt5"][i]
                             and ind["rsi14"][i] >= 50)
                current.append({
                    "code": code, "name": sb.get(code, {}).get("name", ""),
                    "industry": sb.get(code, {}).get("industry", ""),
                    "date": rdays[i], "close": round(float(c[i]), 2),
                    "kdj_k": round(float(ind["k"][i]), 1),
                    "kdj_d": round(float(ind["d"][i]), 1),
                    "dif": round(float(ind["dif"][i]), 3),
                    "dea": round(float(ind["dea"][i]), 3),
                    "rsi14": round(float(ind["rsi14"][i]), 1),
                    "ma20": round(float(ind["ma20"][i]), 2),
                    "amt_ratio": round(float(a[i] / ind["amt5"][i]), 2)
                    if ind["amt5"][i] else None,
                    "multi": multi,
                })
                break
        # 历史：2023-01-01 起
        local = []
        for i in range(60, len(c) - 1):
            if rdays[i] < "20230101":
                continue
            if not (ind["kdj_cross"][i] and ind["macd_cross"][i]):
                continue
            local.append({"code": code, "date": rdays[i], "i": i,
                          "multi": bool(c[i] > ind["ma20"][i]
                                        and a[i] >= 1.2 * ind["amt5"][i]
                                        and ind["rsi14"][i] >= 50),
                          "ret": {}, "exc": {}})
        # 后向收益单独算，避免把 rows 带进大列表
        for s in local:
            i = s["i"]
            entry_i = i + 1
            if entry_i >= len(c) or o[entry_i] <= 0:
                continue
            for hz in (3, 5, 10, 20, 60):
                j = i + hz
                if j >= len(c):
                    continue
                # 3 日与系统 short_horizon 同口径：T+1 开盘买，T+3 开盘卖。
                r = (o[j] / o[entry_i] - 1) if hz == 3 else (c[j] / o[entry_i] - 1)
                s["ret"][hz] = r
                d0, d1 = rdays[entry_i], rdays[j]
                if d0 in idx_pos and d1 in idx_pos and idx_pos[d1] > idx_pos[d0]:
                    b = idxmap[d1] / idxmap[d0] - 1
                    s["exc"][hz] = r - b
        signals.extend(local)
        if n % 500 == 0:
            print(f"      {n}/{len(codes)}", flush=True)

    print("[4/4] 汇总…", flush=True)
    # 只保留 2023 后且至少有 5 日前向收益
    signals = [s for s in signals if s["date"] >= "20230101" and 5 in s["ret"]]
    by_h = {h: stats([s["ret"][h] for s in signals if h in s["ret"]],
                     [s["exc"][h] for s in signals if h in s["exc"]])
            for h in (3, 5, 10, 20, 60)}
    multi = [s for s in signals if s["multi"]]
    multi_by_h = {h: stats([s["ret"][h] for s in multi if h in s["ret"]],
                           [s["exc"][h] for s in multi if h in s["exc"]])
                  for h in (3, 5, 10, 20, 60)}
    # 与系统同区间：2025-01-01 起（Ridge 的三折测试段从 2025 开始）
    sig25 = [s for s in signals if s["date"] >= "20250101"]
    mul25 = [s for s in sig25 if s["multi"]]
    by_h_2025 = {h: stats([s["ret"][h] for s in sig25 if h in s["ret"]],
                          [s["exc"][h] for s in sig25 if h in s["exc"]])
                 for h in (3, 5, 10, 20, 60)}
    multi_by_h_2025 = {h: stats([s["ret"][h] for s in mul25 if h in s["ret"]],
                                [s["exc"][h] for s in mul25 if h in s["exc"]])
                       for h in (3, 5, 10, 20, 60)}
    by_year = {}
    by_year_3d = {}
    multi_by_year_3d = {}
    for y in ("2023", "2024", "2025", "2026"):
        sub = [s for s in signals if s["date"][:4] == y]
        by_year[y] = {"n": len(sub), "5d": stats([s["ret"][5] for s in sub],
                                                [s["exc"][5] for s in sub])}
        by_year_3d[y] = stats([s["ret"][3] for s in sub if 3 in s["ret"]],
                              [s["exc"][3] for s in sub if 3 in s["exc"]])
        msub = [s for s in sub if s["multi"]]
        multi_by_year_3d[y] = stats([s["ret"][3] for s in msub if 3 in s["ret"]],
                                    [s["exc"][3] for s in msub if 3 in s["exc"]])
    out = {
        "definition": {
            "pool": "A股主板，排除ST/退；复权价",
            "kdj": "K上穿D(9,3,3)", "macd": "DIF上穿DEA(12,26,9)",
            "multi": "共振 + close>MA20 + 成交额>=1.2×5日均额 + RSI14>=50",
            "entry": "T+1开盘", "exit": "T+N收盘",
        },
        "current": sorted(current, key=lambda x: (not x["multi"], x["date"]), reverse=True),
        "signals_all": len(signals), "signals_multi": len(multi),
        "by_horizon": by_h, "multi_by_horizon": multi_by_h,
        "by_horizon_2025": by_h_2025, "multi_by_horizon_2025": multi_by_h_2025,
        "by_year": by_year, "by_year_3d": by_year_3d,
        "multi_by_year_3d": multi_by_year_3d,
        "signal_counts_by_year": dict(Counter(s["date"][:4] for s in signals)),
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("signals_all", "signals_multi", "by_horizon",
                                         "multi_by_horizon", "by_horizon_2025",
                                         "multi_by_horizon_2025", "by_year")},
                     ensure_ascii=False, indent=1))
    print(f"当前 {len(current)} 条；结果 → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
