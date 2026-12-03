#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ensemble deep predictions + filters."""
from __future__ import annotations
import json, pickle
from pathlib import Path
import numpy as np, pandas as pd
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
S=pickle.loads((ROOT/"research/selection_lab/deep_strong_preds.pkl").read_bytes())
D=pickle.loads((ROOT/"research/selection_lab/deep_sweep_preds.pkl").read_bytes())
ROWS=pickle.loads((ROOT/"research/selection_lab/rows_prod.pkl").read_bytes())
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/deep_ensemble_results.json"

def main():
    days=list(ROWS["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(ROWS["rows"]) for r in ROWS["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in df.to_dict("records")}
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}; idxpct={str(r["trade_date"]):float(r["pct_chg"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    def prep(raw):
        byday={}
        for (day,code),sc in raw.items(): byday.setdefault(day,[]).append((code,float(sc)))
        out={}
        for day,vals in byday.items():
            vals=sorted(vals,key=lambda x:x[1])
            n=len(vals)
            for i,(c,v) in enumerate(vals): out[(day,c)]=i/(n-1) if n>1 else .5
        return out
    src={}
    for k,v in S.items(): src["S"+k]=prep(v["preds"])
    for k,v in D.items(): src["D"+k]=prep(v["preds"])
    combos={
        "SRNN3+SCNN3":["Srnn_h3","Scnn_h3"],
        "SRNN3+DCNN3":["Srnn_h3","Dcnn_h3"],
        "SRNN3+DCN3+DTR3":["Srnn_h3","Dcnn_h3","Dtr_h3"],
        "SCNN3+SRNN1":["Scnn_h3","Srnn_h1"],
        "SRNN3+SCNN3+SCNN1":["Srnn_h3","Scnn_h3","Scnn_h1"],
    }
    res=[]
    for cname,keys in combos.items():
        # only keys present
        keys=[k for k in keys if k in src]
        if not keys: continue
        allkeys=set().union(*[set(src[k]) for k in keys])
        score={}
        for d,c in allkeys:
            vs=[src[k].get((d,c)) for k in keys]; vs=[x for x in vs if x is not None]
            score[(d,c)]=float(np.mean(vs)) if vs else 0
        # strong filter
        byday={}
        for (day,code),sc in score.items():
            if not (idxpct.get(day,0)>0.5 and breadth.get(day,0)>0.55): continue
            r=rmap.get((day,code)); k=di.get(day)
            if not r or k is None: continue
            if k not in byday or sc>byday[k][0]: byday[k]=(sc,{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)})
        if not byday: continue
        sim=simulate(days,mkt,{k:[v[1]] for k,v in byday.items()},ShortConfig(hold_days=3,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
        ex=[]
        for t in sim["trades"]:
            ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
            if ed not in idxopen or xd not in idxopen: continue
            ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
        ex=np.asarray(ex,dtype=float)
        res.append({"combo":cname,"keys":keys,"n":sim["n_trades"],"cum":sim["return_pct"],"mdd":sim["max_drawdown_pct"],
                    "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                    "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    res.sort(key=lambda x:-(x["ex_win"] or 0))
    OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
