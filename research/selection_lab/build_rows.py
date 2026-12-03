#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build daily candidate rows for selection-v2 research (no stops/positions)."""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import scripts.backtest_plan_portfolio as B  # noqa: E402
import scripts.excess_model as EM  # noqa: E402
from quant.factors import FEATURES_PROD  # noqa: E402

OUT = Path(__file__).resolve().parent / "rows_prod.pkl"


def main():
    pro = B.TX._pro()
    start, end = "20240102", "20261127"
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3, tp_mult=6.0, stop_mult=12.0,
                         selector_mode="small")
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    rows = EM._build_rows(days, mkt, lims, th, hist, plan, idxmap, regime, gate=None, aux=None)
    OUT.write_bytes(pickle.dumps({"days": days, "rows": rows, "features": list(FEATURES_PROD)}, protocol=4))
    print("days", len(days), "signal_days", len(rows), "rows", sum(len(v) for v in rows.values()),
          "size_mb", round(OUT.stat().st_size / 1e6, 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
