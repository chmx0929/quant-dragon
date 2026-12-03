#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build 20-day sequences for deep time-series selection experiments."""
from __future__ import annotations
import math, pickle
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(r"E:/quant-dragon")
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/seq_data.pkl"
WIN=20

def day_feats(q, prev5):
    try:
        o=float(q.get("open") or 0); h=float(q.get("high") or 0); l=float(q.get("low") or 0)
        c=float(q.get("close") or 0); pc=float(q.get("pre_close") or 0)
        if c<=0 or pc<=0: return None
        amt=float(q.get("amount") or 0); tor=float(q.get("turnover_rate") or 0)
        rng=(h-l)/c if c else 0; cp=(c-l)/(h-l) if h>l else 0.5
        vr=amt/(sum(prev5)/len(prev5)) if prev5 and sum(prev5)>0 else 1.0
        return [c/pc-1, float(q.get("pct_chg") or 0)/100, rng, cp,
                math.log1p(max(amt,0)), tor/100, vr,
                (o/pc-1) if o>0 and pc>0 else 0]
    except (TypeError,ValueError):
        return None

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"])
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    mkt=pickle.loads(CACHE.read_bytes())
    X=[]; y2=[]; y1=[]; meta=[]; miss=0
    for r in df.to_dict("records"):
        day=str(r["signal_date"]); i=days.index(day) if day in days else -1
        code=str(r["code"])
        if i<WIN: miss+=1; continue
        seq=[]; amts=[]
        for d in days[i-WIN+1:i+1]:
            q=(mkt.get(d) or {}).get(code)
            if not q: break
            f=day_feats(q, amts[-5:])
            if f is None: break
            seq.append(f); amts.append(float(q.get("amount") or 0))
        if len(seq)!=WIN:
            miss+=1; continue
        X.append(seq); y2.append(float(r.get("excess") or 0)); meta.append((day,code))
    X=np.asarray(X,dtype=np.float32)
    out={"X":X,"y2":np.asarray(y2,dtype=np.float32),"meta":meta,
         "days":days,"window":WIN,"features":["ret","pct","range","close_pos","lnamt","turnover","vr","gap"],
         "note":"T日及以前20日；y2=T+3超额；y1需另算"}
    OUT.write_bytes(pickle.dumps(out,protocol=4))
    print("X",X.shape,"rows",len(y2),"miss",miss,"out_mb",round(OUT.stat().st_size/1e6,1))

if __name__=="__main__": raise SystemExit(main())
