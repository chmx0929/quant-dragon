#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026 H1->H2 test: margin / northbound / dragon-tiger / block trade factors."""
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
from scipy.stats import spearmanr  # noqa: E402

from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import is_main, is_st, num  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
RAW = ROOT / "data" / "plugin" / "flow_factors_2026.pkl"
OUT = ROOT / "artifacts" / "flow_factors_2026_report.json"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
FACTORS = ["margin_ratio", "margin_buy", "short_ratio", "hk_ratio", "top_net", "block_ratio", "block_discount"]


def fetch():
    if RAW.exists(): return pd.read_pickle(RAW)
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = [d for d in sorted(mkt) if d >= "20260101"]
    rows = []
    for k, d in enumerate(days):
        try:
            mg = pro.margin_detail(trade_date=d)
            hk = pro.hk_hold(trade_date=d)
            tl = pro.top_list(trade_date=d)
            bt = pro.block_trade(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print("fetch fail", d, str(e)[:100]); time.sleep(.5); continue
        mm = {str(r["ts_code"]): r for _, r in mg.iterrows()}
        hm = {str(r.get("ts_code") or r.get("code")): r for _, r in hk.iterrows()}
        tm = {}
        for _, r in tl.iterrows():
            c = str(r["ts_code"]); tm.setdefault(c, []).append(r)
        bm = {}
        for _, r in bt.iterrows():
            c = str(r["ts_code"]); bm.setdefault(c, []).append(r)
        for code, q in mkt[d].items():
            if not is_main(code): continue
            amount = num(q.get("amount")) / 1e5
            circ = num(q.get("circ_mv")) / 1e4
            if amount < 2 or circ < 30: continue
            m = mm.get(code); h = hm.get(code)
            margin_ratio = num(m.get("rzye")) / (circ * 1e8) if m is not None and circ else 0
            margin_buy = num(m.get("rzmre")) / (amount * 1e8) if m is not None and amount else 0
            short_ratio = num(m.get("rqye")) / (circ * 1e8) if m is not None and circ else 0
            hk_ratio = num(h.get("ratio")) if h is not None else 0
            top = tm.get(code) or []
            top_net = sum(num(r.get("l_buy")) - num(r.get("l_sell")) for r in top) / (amount * 1e8) if top and amount else 0
            blocks = bm.get(code) or []
            block_amt = sum(num(r.get("amount")) for r in blocks) / 1e8 if blocks else 0
            block_ratio = block_amt / amount if amount else 0
            block_disc = statistics.fmean(num(r.get("price")) / num(q.get("close")) - 1 for r in blocks) if blocks and num(q.get("close")) else 0
            rows.append({"date": d, "code": code, "amount_yuan": num(q.get("amount")) * 1000,
                         "pct": num(q.get("pct_chg")), "turnover": num(q.get("turnover_rate")),
                         "margin_ratio": margin_ratio, "margin_buy": margin_buy, "short_ratio": short_ratio,
                         "hk_ratio": hk_ratio, "top_net": top_net, "block_ratio": block_ratio, "block_discount": block_disc})
        if k % 30 == 0: print("fetch", k, d, len(rows), flush=True)
        time.sleep(.03)
    out = pd.DataFrame(rows); out.to_pickle(RAW); return out


def build(df):
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= "20260101")
    idx = {d: i for i, d in enumerate(days)}
    rows = []
    for d, g in df.groupby("date"):
        i = idx.get(d)
        if i is None or i + 4 >= len(days): continue
        arr = []
        for _, x in g.iterrows():
            q1 = mkt[days[i+1]].get(x["code"]); q4 = mkt[days[i+4]].get(x["code"])
            if not q1 or not q4: continue
            o1 = num(q1.get("open")); o4 = num(q4.get("open"))
            if o1 <= 0 or o4 <= 0: continue
            arr.append((x, o4/o1-1))
        if len(arr) < 10: continue
        mf = statistics.fmean(y for _, y in arr)
        for x, y in arr:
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


def run(df, mkt, days, f, sign, n):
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
    mkt, days, df = build(raw); REG = regime(mkt, days)
    h1 = df[df["date"] <= "20260630"]; h2 = df[df["date"] >= "20260701"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "rows": len(df), "factors": {}}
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
