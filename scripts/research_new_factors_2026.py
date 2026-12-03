#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026 H1->H2 exploratory test of new data factors: moneyflow / cyq / stk_factor.

Direction fixed from H1 2026 IC, evaluated H2 2026. Top1/Top3 only, hold3,
T+1 open -> T+4 open, costs, open limit-up filter, regime both.
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402

from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import is_main, is_st, num  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "new_factors_2026_report.json"
RAW = ROOT / "data" / "plugin" / "new_factors_2026.pkl"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
FACTORS = ["mf_net", "mf_net5", "mf_elg", "winner", "cost_spread", "close_cost",
           "macd", "macd_dif", "kdj_k", "rsi6", "boll_pos", "cci"]


def pro_api():
    import tushare as ts
    from config.settings import tushare_token
    return ts.pro_api(tushare_token())


def fetch():
    if RAW.exists():
        return pd.read_pickle(RAW)
    pro = pro_api()
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = [d for d in sorted(mkt) if d >= "20260101"]
    rows = []
    for k, d in enumerate(days):
        try:
            mf = pro.moneyflow(trade_date=d)
            cy = pro.cyq_perf(trade_date=d)
            sf = pro.stk_factor(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print("fetch fail", d, str(e)[:100]); time.sleep(0.5); continue
        mm = {str(r["ts_code"]): r for _, r in mf.iterrows()}
        cm = {str(r["ts_code"]): r for _, r in cy.iterrows()}
        sm = {str(r["ts_code"]): r for _, r in sf.iterrows()}
        for code, q in mkt[d].items():
            if not is_main(code): continue
            m = mm.get(code); c = cm.get(code); s = sm.get(code)
            if m is None or c is None or s is None: continue
            buy = sum(num(m.get(k)) for k in ("buy_sm_amount", "buy_md_amount", "buy_lg_amount", "buy_elg_amount"))
            sell = sum(num(m.get(k)) for k in ("sell_sm_amount", "sell_md_amount", "sell_lg_amount", "sell_elg_amount"))
            net = (num(m.get("buy_lg_amount")) + num(m.get("buy_elg_amount"))
                   - num(m.get("sell_lg_amount")) - num(m.get("sell_elg_amount")))
            elg = num(m.get("buy_elg_amount")) - num(m.get("sell_elg_amount"))
            total = buy + sell
            c50 = num(c.get("cost_50pct")); c5 = num(c.get("cost_5pct")); c95 = num(c.get("cost_95pct"))
            close = num(q.get("close"))
            hi = num(s.get("boll_upper")); lo = num(s.get("boll_lower"))
            rows.append({"date": d, "code": code, "amount_yuan": num(q.get("amount")) * 1000,
                         "pct": num(q.get("pct_chg")), "turnover": num(q.get("turnover_rate")),
                         "circ": num(q.get("circ_mv")) / 1e4,
                         "mf_net": net / total if total else 0, "mf_elg": elg / total if total else 0,
                         "winner": num(c.get("winner_rate")), "cost_spread": (c95-c5)/c50 if c50 else 0,
                         "close_cost": close/c50 - 1 if c50 else 0,
                         "macd": num(s.get("macd")), "macd_dif": num(s.get("macd_dif")),
                         "kdj_k": num(s.get("kdj_k")), "rsi6": num(s.get("rsi_6")),
                         "boll_pos": (close-lo)/(hi-lo) if hi > lo else 0.5, "cci": num(s.get("cci"))})
        if k % 20 == 0: print("fetched", k, d, len(rows), flush=True)
        time.sleep(0.03)
    df = pd.DataFrame(rows)
    # 5d net flow
    df = df.sort_values(["code", "date"])
    df["mf_net5"] = df.groupby("code")["mf_net"].transform(lambda s: s.rolling(5, min_periods=3).sum())
    df.to_pickle(RAW)
    return df


def build(df):
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= "20260101")
    idx = {d: i for i, d in enumerate(days)}
    rows = []
    for d, g in df.groupby("date"):
        i = idx.get(d)
        if i is None or i + 4 >= len(days): continue
        fwd = []
        for _, x in g.iterrows():
            q1 = mkt[days[i+1]].get(x["code"]); q4 = mkt[days[i+4]].get(x["code"])
            if not q1 or not q4: continue
            o1 = num(q1.get("open")); o4 = num(q4.get("open"))
            if o1 <= 0 or o4 <= 0: continue
            fwd.append((x, o4/o1-1))
        if len(fwd) < 10: continue
        mf = statistics.fmean(y for _, y in fwd)
        for x, y in fwd:
            r = x.to_dict(); r["label"] = y - mf; rows.append(r)
    return mkt, days, pd.DataFrame(rows).fillna(0.0)


def regime(mkt, days):
    out = {}
    for i, d in enumerate(days):
        if i < 21: continue
        above = total = 0; rets = []
        for c, q in mkt[d].items():
            if not is_main(c): continue
            closes = [num(mkt[days[j]].get(c, {}).get("close")) for j in range(i-20, i+1)]
            if len(closes) < 21 or not all(closes): continue
            ma20 = sum(closes[-20:])/20; total += 1
            if closes[-1] > ma20: above += 1
            if closes[-6] > 0: rets.append(closes[-1]/closes[-6]-1)
        if total: out[d] = {"breadth": above/total, "mkt5": statistics.fmean(rets) if rets else 0}
    return out


def ic(df, f):
    vals = []
    for _, g in df.groupby("date"):
        if len(g) >= 10:
            rho = spearmanr(g[f], g["label"]).correlation
            if rho == rho: vals.append(float(rho))
    return statistics.fmean(vals) if vals else 0.0


def signals(df, mkt, days, f, sign, n):
    idx = {d: i for i, d in enumerate(days)}; sig = {}
    for d, g in df.groupby("date"):
        r = REG.get(d)
        if r is None or r["breadth"] < 0.5 or r["mkt5"] <= 0: continue
        g = g.copy(); g["score"] = sign * g[f]
        gs = g.sort_values("score", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        out = []
        for _, x in gs.iterrows():
            q = mkt[days[i+1]].get(x["code"])
            if not q or not valid_bar(q): continue
            if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
            out.append({"code": x["code"], "theme": x["code"], "signal_date": d, "amount_yuan": float(x["amount_yuan"])})
        if out: sig[i] = out
    return sig


def run(df, mkt, days, f, sign, n):
    sig = signals(df, mkt, days, f, sign, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, capacity=.01, stop_pct=0, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None}


def main() -> int:
    global REG
    raw = fetch()
    mkt, days, df = build(raw)
    REG = regime(mkt, days)
    h1 = df[df["date"] <= "20260630"]; h2 = df[df["date"] >= "20260701"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "rows": len(df),
           "h1_rows": len(h1), "h2_rows": len(h2), "factors": {}}
    for f in FACTORS:
        h1ic = ic(h1, f); sign = 1 if h1ic >= 0 else -1
        out["factors"][f] = {"h1_ic": round(h1ic,4), "sign": sign, "h2_ic": round(ic(h2, f),4),
                             "h2_top1": run(h2, mkt, days, f, sign, 1), "h2_top3": run(h2, mkt, days, f, sign, 3)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for f, v in out["factors"].items():
        print(f, "h1", v["h1_ic"], "h2", v["h2_ic"], "top1", v["h2_top1"].get("total_pct"), "top3", v["h2_top3"].get("total_pct"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
