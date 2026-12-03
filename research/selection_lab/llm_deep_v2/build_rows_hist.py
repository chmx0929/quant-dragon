#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建 2022-2023 候选行（严格 PIT）：复用生产 build_plans + EM._build_rows 同一口径。

目的：把「候选分布」微调样本从 2024+ 的 7.5k 扩到 1.5 万+。
- pt1 = 生产同口径（每题材 1 只）=> 与 rows_prod.pkl 完全同分布；
- pt3 = 每题材 3 只（同一 pools 的超集）=> 只用于训练期候选分布增广。
输出 research/selection_lab/llm_deep_v2/rows_hist.pkl
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
import scripts.backtest_plan_portfolio as B  # noqa: E402
import scripts.excess_model as EM  # noqa: E402

OUT = ROOT / "research/selection_lab/llm_deep_v2/rows_hist.pkl"
START, END = "20220104", "20261127"


def main():
    t0 = time.time()
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=START, end_date=END)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[hist] days={len(days)} mkt={time.time()-t0:.0f}s", flush=True)
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    print(f"[hist] hist={time.time()-t0:.0f}s", flush=True)
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    out = {"days": days, "pt1": {}, "pt3": {}}
    for pt in (1, 3):
        t1 = time.time()
        plan = B.build_plans(days, mkt, lims, th, hist, pt, 3, tp_mult=6.0, stop_mult=12.0,
                             selector_mode="small")
        print(f"[hist] plan pt{pt} days={len(plan)} rows={sum(len(v) for v in plan.values())} "
              f"{time.time()-t1:.0f}s", flush=True)
        rows = EM._build_rows(days, mkt, lims, th, hist, plan, idxmap, regime, gate=None, aux=None)
        n = sum(len(v) for v in rows.values())
        print(f"[hist] rows pt{pt} sigdays={len(rows)} rows={n} {time.time()-t1:.0f}s", flush=True)
        out[f"pt{pt}"] = rows
        # 每半年统计
        cnt = {}
        for k, v in rows.items():
            cnt[days[k][:6]] = cnt.get(days[k][:6], 0) + len(v)
        print("[hist] monthly-ish:", {k: cnt[k] for k in sorted(cnt)[:8]}, flush=True)
    out["built"] = time.strftime("%Y-%m-%d %H:%M:%S")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(pickle.dumps(out, protocol=4))
    print(f"[hist] saved {OUT} {OUT.stat().st_size/1e6:.1f}MB total {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
