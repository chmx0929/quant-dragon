#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Search filters on CNN h3 deep predictions."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
PRED=pickle.loads((ROOT/"research/selection_lab/deep_sweep_preds.pkl").read_bytes())["cnn_h3"]["preds"]
ROWS=pickle.loads((ROOT/"research/selection_lab/rows_prod.pkl").read_bytes())
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/cnn_h3_filters.json"

def main():
    days=list(ROWS["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(ROWS["rows"]) for r in ROWS["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in df.to_dict("records")}
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}; idxpct={str(r["trade_date"]):float(r["pct_chg"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    def filt(row,name):
        if name=="base": return idxpct.get(row["signal_date"],0)>0.5 and breadth.get(row["signal_date"],0)>0.55
        if name=="base+score>0": return filt(row,"base") and row["score"]>0
        if name=="base+score>0.5": return filt(row,"base") and row["score"]>0.5
        if name=="base+score>1": return filt(row,"base") and row["score"]>1
        if name=="base+c3>0.3": return filt(row,"base") and row["c3_rank"]>0.3
        if name=="base+c3>0.5": return filt(row,"base") and row["c3_rank"]>0.5
        if name=="base+atr<5": return filt(row,"base") and row["atr_pct"]<5
        if name=="base+atr<6": return filt(row,"base") and row["atr_pct"]<6
        if name=="base+turnover<10": return filt(row,"base") and row["turnover"]<10
        if name=="base+heat>=5": return filt(row,"base") and row["heat"]>=5
        if name=="base+score>0.5+c3>0.3": return filt(row,"base+score>0.5") and row["c3_rank"]>0.3
        if name=="base+score>0.5+atr<6": return filt(row,"base+score>0.5") and row["atr_pct"]<6
        if name=="base+score>0.5+turnover<10": return filt(row,"base+score>0.5") and row["turnover"]<10
        if name=="base+score>0.5+heat>=5": return filt(row,"base+score>0.5") and row["heat"]>=5
        if name=="idx>0.5+breadth>0.6+score>0": return idxpct.get(row["signal_date"],0)>0.5 and breadth.get(row["signal_date"],0)>0.6 and row["score"]>0
        if name=="base+atr<6+score>0.5": return filt(row,"base+atr<6") and row["score"]>0.5
        if name=="base+atr<6+score>1": return filt(row,"base+atr<6") and row["score"]>1
        if name=="base+atr<6+c3>0.3": return filt(row,"base+atr<6") and row["c3_rank"]>0.3
        if name=="base+atr<6+c3>0.5": return filt(row,"base+atr<6") and row["c3_rank"]>0.5
        if name=="base+atr<6+turnover<10": return filt(row,"base+atr<6") and row["turnover"]<10
        if name=="base+atr<6+score>0.5+c3>0.3": return filt(row,"base+atr<6+score>0.5") and row["c3_rank"]>0.3
        if name=="base+atr<6+score>0.5+turnover<10": return filt(row,"base+atr<6+score>0.5") and row["turnover"]<10
        if name=="base+atr<5+score>0.5": return filt(row,"base+atr<5") and row["score"]>0.5
        if name=="idx>1+breadth>0.6+atr<6": return idxpct.get(row["signal_date"],0)>1 and breadth.get(row["signal_date"],0)>0.6 and row["atr_pct"]<6
        if name=="idx>1+breadth>0.6": return idxpct.get(row["signal_date"],0)>1 and breadth.get(row["signal_date"],0)>0.6
        return False
    names=["base+atr<6+score>0.5","base+atr<6+score>1","base+atr<6+c3>0.3","base+atr<6+c3>0.5","base+atr<6+turnover<10","base+atr<6+score>0.5+c3>0.3","base+atr<6+score>0.5+turnover<10","base+atr<5+score>0.5","idx>1+breadth>0.6+atr<6","idx>1+breadth>0.6"]
    out=[]
    for name in names:
        picks=[]
        for (day,code),sc in PRED.items():
            r=rmap.get((day,code))
            if not r: continue
            rr=dict(r); rr["score"]=float(sc)
            if filt(rr,name): picks.append((day,code,float(sc),r))
        byday={}
        for day,code,sc,r in picks:
            if day not in byday or sc>byday[day][0]: byday[day]=(sc,{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)})
        if not byday: continue
        sim=simulate(days,mkt,{di[d]:[v[1]] for d,v in byday.items()},ShortConfig(hold_days=3,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
        ex=[]
        for t in sim["trades"]:
            ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
            if ed not in idxopen or xd not in idxopen: continue
            ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
        ex=np.asarray(ex,dtype=float)
        out.append({"filter":name,"signals":len(byday),"n":sim["n_trades"],"cum":sim["return_pct"],"mdd":sim["max_drawdown_pct"],
                    "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                    "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["cum"] or -999)))
    (OUT).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=2))

if __name__=="__main__": main()
