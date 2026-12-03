#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch Tushare 60min bars for candidate codes and aggregate daily intraday features."""
from __future__ import annotations
import pickle,sys,time
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
import scripts.backtest_plan_portfolio as B
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"; OUT=ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl"

def daily_feats(df):
    out={}
    if df is None or len(df)==0: return out
    d=df.copy(); d["trade_time"]=pd.to_datetime(d["trade_time"]); d["date"]=d.trade_time.dt.strftime("%Y%m%d")
    for day,g in d.groupby("date"):
        g=g.sort_values("trade_time")
        if len(g)<2: continue
        o=float(g.open.iloc[0]); c=float(g.close.iloc[-1]); h=float(g.high.max()); l=float(g.low.min()); vol=float(g.vol.sum()); amt=float(g.amount.sum())
        if o<=0 or c<=0 or h<=l or vol<=0: continue
        vwap=amt/vol if vol else c
        first=float(g.close.iloc[0])/o-1
        last=float(g.close.iloc[-1])/float(g.open.iloc[-1])-1
        cp=(c-l)/(h-l)
        v_first=float(g.vol.iloc[0])/vol; v_last=float(g.vol.iloc[-1])/vol
        out[(day,str(g.ts_code.iloc[0]))]=[first,last,c/o-1,cp,(vwap/c-1),h/l-1,v_first,v_last,float(g.high.iloc[-1])/max(float(g.high.iloc[0]),1e-9)-1]
    return out

def main():
    obj=pickle.loads(ROWS.read_bytes()); rows=[r for d in sorted(obj["rows"]) for r in obj["rows"][d]]
    codes=sorted({str(r["code"]) for r in rows if "2024"<=str(r["signal_date"])<="2026"})
    done={}
    if OUT.exists():
        try: done=pickle.loads(OUT.read_bytes())
        except Exception: done={}
    have={c for (d,c) in done}
    print("codes",len(codes),"have",len(have),flush=True)
    pro=B.TX._pro()
    for i,c in enumerate(codes):
        if c in have: continue
        try:
            df=pro.stk_mins(ts_code=c,freq="60min",start_date="2024-01-01 00:00:00",end_date="2026-11-27 15:00:00")
            got=daily_feats(df); done.update(got)
        except Exception as e:
            print("ERR",c,type(e).__name__,str(e)[:80],flush=True); time.sleep(1)
        if (i+1)%20==0:
            OUT.write_bytes(pickle.dumps(done,protocol=4)); print("[min]",i+1,"/",len(codes),"rows",len(done),flush=True)
    OUT.write_bytes(pickle.dumps(done,protocol=4)); print("saved",len(done),"keys",OUT,flush=True)

if __name__=="__main__": main()
