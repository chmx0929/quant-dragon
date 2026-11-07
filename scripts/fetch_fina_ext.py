# -*- coding: utf-8 -*-
"""拉取财务质量与业绩预告因子（按公告日 PIT），供 PIT 池模型使用。

为什么是这批
------------
技术指标（MACD/KDJ/RSI）与量价同源，58 维实验把 LGBM 从 +45.7% 打到 -17.6%。
真正正交的是「财务质量」与「事件」：
  - fina_indicator_vip：毛利率、净利率、资产负债率、流动比率、周转率、
    ROE、ROE 同比、净利增速、营收增速、单季 ROE/净利率、每股经营现金流；
  - forecast_vip：业绩预告类型与变动幅度中值。
两者都按 `ann_date` 做 PIT（公告日 <= T），不用报告期，避免未公告先知道。

产物：
  data/backtest/cache/fina_ext_panel.pkl
      {code: [[ann_date, v1..v12], ...]}（按 ann_date 升序）
  data/backtest/cache/forecast_panel.pkl
      {code: [[ann_date, fc_type, fc_mid], ...]}

用法：python scripts/fetch_fina_ext.py
"""
from __future__ import annotations

import pickle
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache"

FIN_COLS = [
    "grossprofit_margin",
    "netprofit_margin",
    "debt_to_assets",
    "current_ratio",
    "quick_ratio",
    "cash_ratio",
    "assets_turn",
    "ar_turn",
    "ca_turn",
    "fa_turn",
    "roe",
    "roe_waa",
    "roe_dt",
    "roe_yoy",
    "roa",
    "roa_yearly",
    "npta",
    "roic",
    "netprofit_yoy",
    "dt_netprofit_yoy",
    "or_yoy",
    "tr_yoy",
    "q_sales_yoy",
    "q_op_qoq",
    "q_roe",
    "q_npta",
    "q_ocf_to_sales",
    "eps",
    "dt_eps",
    "bps",
    "ocfps",
    "retainedps",
    "profit_dedt",
    "op_income",
    "ebit",
    "ebitda",
    "netdebt",
    "equity_yoy",
    "assets_yoy",
    "cfps_yoy"]


def _periods(start="20230331", end="20260930") -> list[str]:
    out = []
    for y in range(int(start[:4]), int(end[:4]) + 1):
        for md in ("0331", "0630", "0930", "1231"):
            p = f"{y}{md}"
            if start <= p <= end:
                out.append(p)
    return out


def main() -> int:
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    fin = defaultdict(list)
    fc = defaultdict(list)
    periods = _periods()
    print(f"[fina] {len(periods)} 个报告期", flush=True)
    for p in periods:
        try:
            df = pro.fina_indicator_vip(period=p)
        except Exception as e:  # noqa: BLE001
            print(f"  {p} fina 失败 {type(e).__name__}: {str(e)[:80]}", flush=True)
            df = None
        n = 0
        if df is not None and len(df):
            for rec in df.to_dict("records"):
                code = str(rec.get("ts_code") or "")
                ann = str(rec.get("ann_date") or "")
                if not code or not ann:
                    continue
                vals = []
                for c in FIN_COLS:
                    try:
                        v = float(rec.get(c))
                        vals.append(v if v == v else None)
                    except (TypeError, ValueError):
                        vals.append(None)
                fin[code].append([ann] + vals)
                n += 1
        print(f"  {p} 财务 {n}", flush=True)
        try:
            fdf = pro.forecast_vip(period=p)
        except Exception:  # noqa: BLE001
            fdf = None
        m = 0
        if fdf is not None and len(fdf):
            for rec in fdf.to_dict("records"):
                code = str(rec.get("ts_code") or "")
                ann = str(rec.get("ann_date") or "")
                if not code or not ann:
                    continue
                try:
                    lo = float(rec.get("p_change_min"))
                    hi = float(rec.get("p_change_max"))
                    mid = (lo + hi) / 2 if (lo == lo and hi == hi) else None
                except (TypeError, ValueError):
                    mid = None
                try:
                    t = float(rec.get("type")) if rec.get("type") is not None else None
                except (TypeError, ValueError):
                    t = None
                fc[code].append([ann, t, mid])
                m += 1
        print(f"  {p} 预告 {m}", flush=True)

    for d in (fin, fc):
        for code in d:
            d[code].sort(key=lambda x: x[0])
    CACHE.mkdir(parents=True, exist_ok=True)
    meta = {"fetched_at": datetime.now().isoformat(timespec="seconds"),
            "fin_cols": FIN_COLS, "periods": periods}
    (CACHE / "fina_ext_panel.pkl").write_bytes(pickle.dumps({"cols": FIN_COLS,
                                                             "rows": dict(fin), **meta}))
    (CACHE / "forecast_panel.pkl").write_bytes(pickle.dumps({"rows": dict(fc), **meta}))
    print(f"[fina] 财务 {len(fin)} 只 / 预告 {len(fc)} 只", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
