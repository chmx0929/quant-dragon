# -*- coding: utf-8 -*-
"""KDJ+MACD 金叉共振 v2（用户 2026-11-14 定义）。

规则
----
- KDJ 金叉：K 上穿 D(9,3,3)
- MACD 金叉：DIF 上穿 DEA(12,26,9)
- 两金叉**同日**或**间隔 ≤2 个交易日**：信号日 = 较晚那次金叉日
- 附加共振（可选，分别统计）：
    ma  = MA5 上穿 MA10（价格）
    vol = 成交额 5 日均线上穿 10 日均线（量能代理；本地缓存无成交量字段）
- 买入：信号日 T+1 开盘；卖出：T+3 开盘
- 基准：上证 000001.SH 同日期 close→close
- 剔除：ST/*ST/退、上市不足 60 个交易日、信号日涨跌停、次日开盘涨停

产物：artifacts/kdj_macd_resonance_v2.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from research.legacy.kdj_macd_resonance import (  # noqa: E402
    CACHE, D1113, SB, adjusted_ohlc, indicators, is_main,
    load_json_array, stats,
)

OUT = ROOT / "artifacts" / "kdj_macd_resonance_v2.json"


def ma_cross(c: np.ndarray, n1: int, n2: int) -> np.ndarray:
    out = np.zeros(len(c), dtype=bool)
    if len(c) < n2 + 1:
        return out
    a = np.convolve(c, np.ones(n1), "valid") / n1
    b = np.convolve(c, np.ones(n2), "valid") / n2
    # a[i] 对应 c[i+n1-1]；b[i] 对应 c[i+n2-1]；对齐到末尾
    k = n2 - n1
    if k < 0:
        return out
    a2 = a[k:]
    m = min(len(a2), len(b))
    a2, b2 = a2[:m], b[:m]
    start = n2 - 1
    cross = np.zeros(len(a2), dtype=bool)
    cross[1:] = (a2[1:] > b2[1:]) & (a2[:-1] <= b2[:-1])
    out[start:start + len(cross)] = cross
    return out


def main() -> int:
    print("[1/4] 加载日线…", flush=True)
    mkt = __import__("pickle").loads(CACHE.read_bytes())
    d13 = {r["ts_code"]: r for r in load_json_array(D1113)}
    for c, r in d13.items():
        mkt.setdefault("20261113", {})[c] = r
    days = sorted(mkt)
    sb = {r["ts_code"]: r for r in load_json_array(SB)}
    print(f"      {len(days)} 日 / {len(mkt[days[-1]])} 只", flush=True)

    print("[2/4] 上证…", flush=True)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20221201",
                          end_date="20261113").sort_values("trade_date")
    idxmap = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}

    print("[3/4] 信号…", flush=True)
    current, recent, signals = [], [], []
    codes = [c for c in mkt[days[-1]] if is_main(c)]
    for n, code in enumerate(codes, 1):
        name = sb.get(code, {}).get("name", "")
        if "ST" in name or "退" in name:
            continue
        rows = [mkt[d][code] for d in days if code in mkt[d]]
        rdays = [d for d in days if code in mkt[d]]
        if len(rows) < 80:
            continue
        o, h, lo, c, a = adjusted_ohlc(rows)
        ind = indicators(o, h, lo, c, a)
        kd = ind["kdj_cross"]
        md = ind["macd_cross"]
        ma_c = ma_cross(c, 5, 10)
        vol_c = ma_cross(a, 5, 10)
        sig = np.zeros(len(c), dtype=bool)
        for t in range(2, len(c)):
            k_recent = bool(kd[max(0, t - 2):t + 1].any())
            m_recent = bool(md[max(0, t - 2):t + 1].any())
            if k_recent and m_recent and (kd[t] or md[t]):
                sig[t] = True
        ld = str(sb.get(code, {}).get("list_date") or "")
        # 先扫最近 3 日：不需要前向收益，避免被 len(c)-3 截掉。
        for t in range(max(60, len(c) - 3), len(c)):
            if rdays[t] < "20261111" or not sig[t]:
                continue
            if ld and sum(1 for d in rdays[:t + 1] if d >= ld) < 60:
                continue
            pct = float(rows[t].get("pct_chg") or 0)
            if abs(pct) >= 9.8:
                continue
            base = {"code": code, "name": name, "date": rdays[t],
                    "industry": sb.get(code, {}).get("industry", ""),
                    "ret": None, "exc": None,
                    "ma": bool(ma_c[t]), "vol": bool(vol_c[t]),
                    "close": round(float(c[t]), 2),
                    "kdj_k": round(float(ind["k"][t]), 1),
                    "kdj_d": round(float(ind["d"][t]), 1),
                    "dif": round(float(ind["dif"][t]), 3),
                    "dea": round(float(ind["dea"][t]), 3),
                    "rsi14": round(float(ind["rsi14"][t]), 1),
                    "amount": round(float(a[t]), 0)}
            if rdays[t] == "20261113":
                current.append(base)
            if "20261111" <= rdays[t] <= "20261113":
                recent.append(base)
        for t in range(60, len(c) - 3):
            if rdays[t] < "20230101" or rdays[t] > "20261110" or not sig[t]:
                continue
            # 上市不足 60 个交易日
            if ld:
                listed = sum(1 for d in rdays[:t + 1] if d >= ld)
                if listed < 60:
                    continue
            pct = float(rows[t].get("pct_chg") or 0)
            if abs(pct) >= 9.8:
                continue
            entry = t + 1
            if entry >= len(c) or o[entry] <= 0:
                continue
            # 次日开盘涨停（无法买入）
            if rows[entry].get("pre_close") and \
                    o[entry] / float(rows[entry]["pre_close"]) - 1 >= 0.098:
                continue
            exit_i = t + 3
            if exit_i >= len(c):
                continue
            d0, d1 = rdays[entry], rdays[exit_i]
            if d0 not in idxmap or d1 not in idxmap:
                continue
            r = o[exit_i] / o[entry] - 1
            b = idxmap[d1] / idxmap[d0] - 1
            rec = {"code": code, "name": name, "date": rdays[t],
                   "industry": sb.get(code, {}).get("industry", ""),
                   "ret": r, "exc": r - b,
                   "ma": bool(ma_c[t]), "vol": bool(vol_c[t]),
                   "close": round(float(c[t]), 2),
                   "kdj_k": round(float(ind["k"][t]), 1),
                   "kdj_d": round(float(ind["d"][t]), 1),
                   "dif": round(float(ind["dif"][t]), 3),
                   "dea": round(float(ind["dea"][t]), 3),
                   "rsi14": round(float(ind["rsi14"][t]), 1),
                   "amount": round(float(a[t]), 0)}
            signals.append(rec)
            if rdays[t] == "20261113":
                current.append(rec)
            if "20261111" <= rdays[t] <= "20261113":
                recent.append(rec)
        if n % 500 == 0:
            print(f"      {n}/{len(codes)}", flush=True)

    print("[4/4] 汇总…", flush=True)
    def subset(flag):
        return [s for s in signals if flag(s)]

    def agg(rows):
        return stats([s["ret"] for s in rows], [s["exc"] for s in rows])

    variants = {
        "base": lambda s: True,
        "ma": lambda s: s["ma"],
        "vol": lambda s: s["vol"],
        "resonance": lambda s: s["ma"] or s["vol"],
        "both": lambda s: s["ma"] and s["vol"],
    }
    allstats = {k: agg(subset(f)) for k, f in variants.items()}
    y25 = {k: agg([s for s in subset(f) if s["date"] >= "20250101"])
           for k, f in variants.items()}
    y26 = {k: agg([s for s in subset(f) if s["date"] >= "20260101"])
           for k, f in variants.items()}
    by_year_res = {}
    for y in ("2023", "2024", "2025", "2026"):
        sub = [s for s in subset(variants["resonance"]) if s["date"][:4] == y]
        by_year_res[y] = agg(sub)
    out = {
        "definition": {
            "pool": "A股主板；排除ST/*ST/退、上市<60交易日",
            "cross": "KDJ金叉与MACD金叉同日或间隔<=2个交易日；信号日=较晚金叉日",
            "resonance": "MA5上穿MA10 或 成交额5日均线上穿10日均线",
            "entry": "T+1开盘", "exit": "T+3开盘",
            "exclude": "信号日涨跌停、次日开盘涨停",
        },
        "counts": {k: len(subset(f)) for k, f in variants.items()},
        "stats": allstats, "stats_2025": y25, "stats_2026": y26,
        "by_year_resonance": by_year_res,
        "current": sorted(current, key=lambda x: (not (x["ma"] or x["vol"]), x["code"]),
                          reverse=True),
        "recent": sorted(recent, key=lambda x: (x["date"], x["code"]), reverse=True),
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("counts", "stats", "stats_2025",
                                         "stats_2026", "by_year_resonance")},
                     ensure_ascii=False, indent=1))
    print(f"当前 {len(current)} 条 / 近3日 {len(recent)} 条 → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
