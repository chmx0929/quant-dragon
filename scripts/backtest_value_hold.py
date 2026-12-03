#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族持有期扫描：3 / 10 / 20 / 60 个交易日（2026-11-16）。

背景
----
大佬·价值族的 rank IC 首次转正（+0.0191），但 3 日持有的绝对收益是 -36%。
两种可能：① 信号方向对但持有期太短，费用与噪声吃掉收益；② 只是统计巧合。
本脚本固定信号、撮合与费用口径，只改持有期，看收益/回撤/胜率是否随持有期改善。

口径
----
- 信号：与 scripts/backtest_schemes.py 一致的「价值族」评分（段永平/巴菲特/林奇），
  每日取前 5 名；T 日收盘出信号，T+1 开盘买入。
- 撮合：quant.backtest.short_horizon.simulate（整手、真实费用、1% ADV 容量、
  涨停开盘不买、跌停开盘不卖），3 仓等权、同题材最多 10 只。
- 唯一变量：hold_days 取 3 / 10 / 20 / 60，第 h 日开盘卖出。

输出：data/backtest/value_hold_sweep.json + 控制台表格。
"""
from __future__ import annotations

import json
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scipy.stats import spearmanr  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.masters import (family_score, industry_momentum,  # noqa: E402
                                  percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE, hist, is_main, is_st, num  # noqa: E402

START_DATE = "20240102"
HOLDS = (3, 10, 20, 60)
OUT = ROOT / "data" / "backtest" / "value_hold_sweep.json"
TOP_N = 5
IDX = {}


def _annualized(total_pct, n_days):
    if n_days <= 0 or total_pct <= -100:
        return None
    return round(((1 + total_pct / 100) ** (252 / n_days) - 1) * 100, 2)


def build_signals(days, mkt, meta, pit):
    """逐日算价值族评分取前 TOP_N；同时收集 3 日超额 IC（排序质量，与持有期无关）。"""
    signals, ics = {}, []
    for i, day in enumerate(days):
        if i < 21 or i + 4 >= len(days):
            continue
        feats = {}
        for code, q in mkt[day].items():
            if not is_main(code):
                continue
            name = str((meta.get(code) or {}).get("name") or "")
            if is_st(name):
                continue
            cl, am = hist(mkt, days, code, i)
            feats[code] = (q, cl, am)
        if not feats:
            continue
        moms = {c: (cl[-1] / cl[-21] - 1) for c, (q, cl, am) in feats.items()
                if len(cl) >= 21 and cl[-21]}
        pm = percentile_map(moms)
        ind_of = {c: str((meta.get(c) or {}).get("industry") or "") for c in feats}
        ind_mom = industry_momentum(moms, ind_of)
        qs = [f[0] for f in feats.values()]
        n = len(qs) or 1
        mctx = {"limit_up": sum(1 for x in qs if num(x.get("pct_chg")) >= 9.8),
                "up_ratio": sum(1 for x in qs if num(x.get("pct_chg")) > 0) / n}
        fund = pit.snapshot_with_pct(day)
        cand = []
        for code, (q, cl, am) in feats.items():
            r = score_masters(q, cl, am, mom20_pct=pm.get(code),
                              industry_mom=ind_mom.get(ind_of.get(code)),
                              market_ctx=mctx, fund=fund.get(code))
            if not r:
                continue
            fr = family_score(r["detail"], "value")
            if fr:
                cand.append((fr["score"], code, q))
        if not cand:
            continue
        cand.sort(key=lambda x: -x[0])
        signals[i] = [{"code": c,
                       "theme": str((meta.get(c) or {}).get("industry") or c),
                       "signal_date": day,
                       "amount_yuan": num(q.get("amount")) * 1000}
                      for _, c, q in cand[:TOP_N]]
        if len(cand) >= 10 and days[i + 3] in mkt and day in IDX and days[i + 3] in IDX:
            ex = []
            for sc, code, q in cand:
                c0 = mkt[day].get(code)
                c3 = mkt[days[i + 3]].get(code)
                if not c0 or not c3 or not num(c0.get("close")):
                    continue
                fwd = num(c3.get("close")) / num(c0.get("close")) - 1
                ex.append((sc, fwd - (IDX[days[i + 3]] / IDX[day] - 1)))
            if len(ex) >= 10:
                rho = spearmanr([x[0] for x in ex], [x[1] for x in ex]).correlation
                if rho == rho:
                    ics.append(float(rho))
    return signals, ics


def main():
    global IDX
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= START_DATE)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    IDX = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    pit = PitFund()
    signals, ics = build_signals(days, mkt, meta, pit)
    if not signals:
        print("no value signals", file=sys.stderr)
        return 2
    start = min(signals)
    window = [days[start], days[-1]]
    # 指数缓存可能比行情缓存少 1 天 ⇒ 取窗口内最近可用的两端，而不是要求精确命中。
    d0 = next((d for d in sorted(IDX) if d >= window[0]), None)
    d1 = max((d for d in IDX if d <= window[1]), default=None)
    bench, bench_window = None, None
    if d0 and d1 and d0 < d1:
        bench = round((IDX[d1] / IDX[d0] - 1) * 100, 2)
        bench_window = [d0, d1]
    rows = []
    for h in HOLDS:
        cfg = ShortConfig(hold_days=h, capital=1000000, max_positions=3, per_theme=10,
                          stop_pct=EXEC_STOP_PCT, exit_mode=EXEC_EXIT_MODE)
        res = simulate(days, mkt, signals, cfg, start=start, end=len(days))
        n_span = len(days) - start - h
        rows.append({"hold_days": h,
                     "total_pct": res["return_pct"],
                     "ann_pct": _annualized(res["return_pct"], n_span),
                     "mdd_pct": res["max_drawdown_pct"],
                     "win_pct": res["win_pct"],
                     "mean_trade_pct": res["mean_trade_pct"],
                     "n_trades": res["n_trades"],
                     "mean_hold_days": res["mean_hold_days"],
                     "unresolved": res["unresolved_positions"]})
    # 分年稳定性：每一年单独从现金起跑，避免「某一年赚的」被累计曲线掩盖
    segs = []
    for y in sorted({d[:4] for d in days[start:]}):
        idxs = [j for j, d in enumerate(days) if d[:4] == y and j >= start]
        if len(idxs) > 30:
            segs.append((y, idxs[0], idxs[-1] + 1))
    by_year = {}
    for h in HOLDS:
        cfg = ShortConfig(hold_days=h, capital=1000000, max_positions=3, per_theme=10,
                          stop_pct=EXEC_STOP_PCT, exit_mode=EXEC_EXIT_MODE)
        row = []
        for y, s0, e0 in segs:
            if e0 - s0 <= h + 1:
                continue
            rr = simulate(days, mkt, signals, cfg, start=s0, end=e0)
            row.append({"year": y, "total_pct": rr["return_pct"],
                        "n_trades": rr["n_trades"], "mdd_pct": rr["max_drawdown_pct"]})
        by_year[h] = row
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": window,
           "benchmark_sh_pct": bench, "benchmark_window": bench_window,
           "rank_ic_3d": (round(statistics.fmean(ics), 4) if ics else None),
           "ic_days": len(ics), "signal_days": len(signals),
           "rule": "价值族（段永平/巴菲特/林奇）每日前 5；T+1 开盘买、第 h 日开盘卖；3 仓等权；真实费用",
           "holds": rows, "by_year": by_year}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("窗口", window[0], "~", window[1], "| 上证", bench, "% | rankIC(3d)", out["rank_ic_3d"], "| 信号日", len(signals))
    print("持有   累计%    年化%     回撤%    胜率%    均笔%   笔数")
    for r in rows:
        print("%4d %8.2f %8s %8.2f %7s %8s %5d" % (r["hold_days"], r["total_pct"],
              r["ann_pct"], r["mdd_pct"], r["win_pct"], r["mean_trade_pct"], r["n_trades"]))
    for h in HOLDS:
        seg = " ".join("%s:%+.2f%%(%d)" % (x["year"], x["total_pct"], x["n_trades"])
                       for x in by_year.get(h, []))
        print("分年", h, "日 |", seg)
    print("→", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())