#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply market filters to deep sequence predictions; try ensembles."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
PRED=ROOT/"research/selection_lab/deep_sweep_preds.pkl"
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/deep_filter_results.json"

def main():
    preds=pickle.loads(PRED.read_bytes()); obj=pickle.loads(ROWS.read_bytes())
    days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    rows=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); rows["signal_date"]=rows["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in rows.to_dict("records")}
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}; idxpct={str(r["trade_date"]):float(r["pct_chg"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    testdays=set(rows[(rows.signal_date>="20250101")].signal_date)
    filters={
        "all":lambda d,f:True,
        "score>0":lambda d,f:True,
        "idx>0.5+breadth>0.55":lambda d,f:(idxpct.get(d,0)>0.5 and breadth.get(d,0)>0.55),
        "idx>0+breadth>0.55":lambda d,f:(idxpct.get(d,0)>0 and breadth.get(d,0)>0.55),
        "idx>0.5+breadth>0.5":lambda d,f:(idxpct.get(d,0)>0.5 and breadth.get(d,0)>0.5),
        "idx>0+breadth>0.6":lambda d,f:(idxpct.get(d,0)>0 and breadth.get(d,0)>0.6),
    }
    # combine model predictions by rank avg for same hold
    ensembles={}
    for h in (1,2,3):
        keys=[k for k in preds if k.endswith(f"_h{h}")]
        allkeys=set().union(*[set(preds[k]["preds"]) for k in keys])
        sc={}
        for (d,c) in allkeys:
            vals=[]
            for k in keys:
                v=preds[k]["preds"].get((d,c))
                if v is not None: vals.append(v)
            # rank needs cross-sectional; use average raw after zscore per model
            sc[(d,c)]=np.mean(vals) if vals else 0
        # rank per day
        byday={}
        for (d,c),v in sc.items(): byday.setdefault(d,[]).append((c,v))
        rank={ (d,c): (idx/(len(vals)-1) if len(vals)>1 else .5) for d,vals in byday.items() for idx,(c,v) in enumerate(sorted(vals,key=lambda x:x[1])) }
        ensembles[h]=rank
    allmodels={f"{m}_h{h}":v["preds"] for m,h in [(m,h) for m in ("lstm","gru","cnn","tr") for h in (1,2,3)] for k,v in [("k",None)] if False}
    allmodels={}
    for m in ("lstm","gru","cnn","tr"):
        for h in (1,2,3): allmodels[f"{m}_h{h}"]=preds[f"{m}_h{h}"]["preds"]
    for h in (1,2,3): allmodels[f"ens_h{h}"]=ensembles[h]
    res=[]
    for name,pdct in allmodels.items():
        h=int(name.split("_h")[-1])
        for label,f in filters.items():
            sig={}
            for (day,code),sc in pdct.items():
                if not f(day,float(sc)): continue
                if label=="score>0" and sc<=0: continue
                r=rmap.get((day,code)); k=di.get(day)
                if not r or k is None: continue
                if k not in sig or sc>sig[k][0]:
                    sig[k]=(sc,[{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}])
            if not sig: continue
            sim=simulate(days,mkt,{k:v[1] for k,v in sig.items()},ShortConfig(hold_days=h,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            ex=[]
            for t in sim["trades"]:
                ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                if ed not in idxopen or xd not in idxopen: continue
                ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
            ex=np.asarray(ex,dtype=float)
            res.append({"name":name,"filter":label,"n":sim["n_trades"],"cum":sim["return_pct"],"mdd":sim["max_drawdown_pct"],
                        "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                        "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    res.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["cum"] or -999)))
    (OUT).write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps([r for r in res if r["n"]>=50][:25],ensure_ascii=False,indent=2))

if __name__=="__main__": main()
