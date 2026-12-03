#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Search filters on strong-market deep RNN/CNN predictions."""
from __future__ import annotations
import json, pickle
from pathlib import Path
import numpy as np, pandas as pd
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
D=pickle.loads((ROOT/"research/selection_lab/deep_strong_preds.pkl").read_bytes())
ROWS=pickle.loads((ROOT/"research/selection_lab/rows_prod.pkl").read_bytes())
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/deep_strong_filters.json"

def main():
    days=list(ROWS["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(ROWS["rows"]) for r in ROWS["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in df.to_dict("records")}
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}; idxpct={str(r["trade_date"]):float(r["pct_chg"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    def cond(row,name):
        b=idxpct.get(row["signal_date"],0)>0.5 and breadth.get(row["signal_date"],0)>0.55
        if not b: return False
        if name=="base": return True
        if name=="score>0": return row["score"]>0
        if name=="score>0.5": return row["score"]>0.5
        if name=="score>1": return row["score"]>1
        if name=="c3>0.3": return row["c3_rank"]>0.3
        if name=="c3>0.5": return row["c3_rank"]>0.5
        if name=="atr<6": return row["atr_pct"]<6
        if name=="atr<5": return row["atr_pct"]<5
        if name=="turnover<10": return row["turnover"]<10
        if name=="heat>=5": return row["heat"]>=5
        if name=="score>0+c3>0.3": return row["score"]>0 and row["c3_rank"]>0.3
        if name=="score>0+atr<6": return row["score"]>0 and row["atr_pct"]<6
        if name=="score>0+turnover<10": return row["score"]>0 and row["turnover"]<10
        if name=="score>0.5+c3>0.3": return row["score"]>0.5 and row["c3_rank"]>0.3
        if name=="score>0.5+atr<6": return row["score"]>0.5 and row["atr_pct"]<6
        return False
    names=["base","score>0","score>0.5","score>1","c3>0.3","c3>0.5","atr<6","atr<5","turnover<10","heat>=5","score>0+c3>0.3","score>0+atr<6","score>0+turnover<10","score>0.5+c3>0.3","score>0.5+atr<6"]
    out=[]
    for key,obj in D.items():
        h=int(key.split("_h")[-1]); model=key.split("_h")[0]
        for name in names:
            byday={}
            for (day,code),sc in obj["preds"].items():
                r=rmap.get((day,code)); k=di.get(day)
                if not r or k is None: continue
                rr=dict(r); rr["score"]=float(sc)
                if not cond(rr,name): continue
                if k not in byday or sc>byday[k][0]: byday[k]=(sc,{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)})
            if not byday: continue
            sim=simulate(days,mkt,{k:[v[1]] for k,v in byday.items()},ShortConfig(hold_days=h,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            ex=[]
            for t in sim["trades"]:
                ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                if ed not in idxopen or xd not in idxopen: continue
                ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
            ex=np.asarray(ex,dtype=float)
            out.append({"model":model,"hold":h,"filter":name,"n":sim["n_trades"],"cum":sim["return_pct"],"mdd":sim["max_drawdown_pct"],
                        "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                        "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["cum"] or -999)))
    OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps([x for x in out if x["n"]>=50][:20],ensure_ascii=False,indent=2))

if __name__=="__main__": main()
