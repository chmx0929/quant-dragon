#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026 theme-rotation test: THS concept momentum -> member stock Top1/Top3.

H2 2026 only (H1 descriptive). Static membership is a known limitation.
Top1/Top3, hold3, T+1 open, costs, open limit-up filter, market regime.
"""
from __future__ import annotations

import json
import pickle
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import build, is_st, num  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
RAW = ROOT / "data" / "plugin" / "ths_daily_2026.pkl"
OUT = ROOT / "artifacts" / "theme_rotation_2026_report.json"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def fetch_ths():
    if RAW.exists(): return pd.read_pickle(RAW)
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    days = [d for d in sorted(pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())) if d >= "20260101"]
    rows = []
    for k, d in enumerate(days):
        try:
            df = pro.ths_daily(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print("ths fail", d, str(e)[:100]); time.sleep(.5); continue
        for _, r in df.iterrows():
            rows.append({"date": d, "ts_code": str(r["ts_code"]), "close": num(r.get("close")),
                         "pct": num(r.get("pct_change"))})
        if k % 30 == 0: print("ths", k, d, len(rows), flush=True)
        time.sleep(.03)
    out = pd.DataFrame(rows); out.to_pickle(RAW); return out


def main() -> int:
    mkt, days, _ = build()
    meta_stocks = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    ths = fetch_ths()
    # concept metadata
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    idx = pro.ths_index()
    meta = pickle.loads((CACHE / "ths_index_meta.pkl").read_bytes()) if (CACHE / "ths_index_meta.pkl").exists() else {}
    members = pickle.loads((CACHE / "ths_full_893.pkl").read_bytes())
    code_name = {str(r["ts_code"]): str(r["name"]) for _, r in idx.iterrows()
                 if str(r.get("exchange")) == "A" and str(r.get("type")) == "N"}
    # only themes with member map
    ths = ths[ths["ts_code"].map(code_name).isin(members.keys())].copy()
    ths["name"] = ths["ts_code"].map(code_name)
    ths = ths.sort_values(["ts_code", "date"])
    ths["mom5"] = ths.groupby("ts_code")["close"].pct_change(5)
    ths["mom20"] = ths.groupby("ts_code")["close"].pct_change(20)
    # market regime
    reg = {}
    mdays = sorted(d for d in mkt if d >= "20260101")
    for i, d in enumerate(mdays):
        if i < 21: continue
        above = total = 0; rets = []
        for c, q in mkt[d].items():
            if not c.startswith(MAIN): continue
            closes = [num(mkt[mdays[j]].get(c, {}).get("close")) for j in range(i-20, i+1)]
            if len(closes) < 21 or not all(closes): continue
            ma20 = sum(closes[-20:])/20; total += 1
            if closes[-1] > ma20: above += 1
            if closes[-6] > 0: rets.append(closes[-1]/closes[-6]-1)
        if total: reg[d] = {"breadth": above/total, "mkt5": statistics.fmean(rets) if rets else 0}
    # stock 5d returns
    stock_mom = {}
    for i, d in enumerate(mdays):
        if i < 5: continue
        for c, q in mkt[d].items():
            if not c.startswith(MAIN) or is_st(str((meta_stocks.get(c) or {}).get("name") or "")): continue
            closes = [num(mkt[mdays[j]].get(c, {}).get("close")) for j in range(i-5, i+1)]
            if len(closes) == 6 and closes[0] > 0:
                stock_mom[(d, c)] = closes[-1]/closes[0]-1
    idx_day = {d: i for i, d in enumerate(mdays)}
    results = {}
    for side in ("momentum", "reversal"):
        sig = {}
        for d, g in ths[ths["date"] >= "20260701"].groupby("date"):
            r = reg.get(d)
            if r is None or r["breadth"] < 0.5 or r["mkt5"] <= 0: continue
            g = g.dropna(subset=["mom5"]).copy()
            if g.empty: continue
            g = g.sort_values("mom5", ascending=(side == "reversal")).head(3)
            picks = []
            for _, t in g.iterrows():
                mem = members.get(t["name"]) or set()
                cand = [(stock_mom.get((d, c), -9), c) for c in mem if c in mkt[d] and (d, c) in stock_mom]
                if not cand: continue
                _, c = max(cand)
                picks.append(c)
            if not picks: continue
            i = idx_day.get(d)
            if i is None: continue
            out = []
            for c in picks[:3]:
                q = mkt[mdays[i+1]].get(c)
                if not q or not valid_bar(q): continue
                if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
                out.append({"code": c, "theme": c, "signal_date": d, "amount_yuan": num(q.get("amount")) * 1000})
            if out: sig[i] = out
        for n in (1, 3):
            sig_n = {i: v[:n] for i, v in sig.items()}
            res = simulate(mdays, mkt, sig_n, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                           per_theme=10, capacity=.01, stop_pct=0, exit_mode="open",
                                                           same_day_reentry=True), start=min(sig_n) if sig_n else 0, end=len(mdays))
            curve = res["equity_curve"]; trades = res["trades"]
            total = curve[-1]/curve[0]-1 if curve else 0
            m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
            mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
            results[f"{side}_top{n}"] = {"total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
                                          "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
                                          "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "period": ["20260701", "20261231"],
           "themes": int(ths["name"].nunique()), "results": results,
           "note": "静态成分；仅 H2 2026；前 3 题材各选 5 日动量最高成分"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
