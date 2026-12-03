#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Maximize excess win rate: hold1, top1, horizon-1 models + filters."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
from lightgbm import LGBMRegressor, LGBMClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
V5=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    def ex1(r):
        i=di.get(str(r["signal_date"]));
        if i is None or i+2>=len(days): return np.nan
        ed,xd=days[i+1],days[i+2]; c=str(r["code"]); q0=(mkt.get(ed) or {}).get(c); q1=(mkt.get(xd) or {}).get(c)
        if not q0 or not q1: return np.nan
        try:
            e=float(q0.get("open") or 0); x=float(q1.get("open") or 0); ie=idxopen.get(ed); ix=idxopen.get(xd)
            if e<=0 or x<=0 or not ie or not ix: return np.nan
            return (x/e-1)-(ix/ie-1)
        except (TypeError,ValueError): return np.nan
    df["ex1"]=df.apply(ex1,axis=1); df["breadth"]=df.signal_date.map(breadth)
    preds={}
    for fname,tr_end,ts,te in FOLDS:
        tr=df[(df.signal_date<=tr_end)&df.ex1.notna()]; te_df=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
        Xtr=tr[V5].astype(float).values; y=tr["ex1"].astype(float).values; Xte=te_df[V5].astype(float).values
        te_df["lgbm"]=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,y).predict(Xte)
        te_df["ridge"]=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(Xtr,y).predict(Xte)
        te_df["clf"]=LGBMClassifier(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,(y>0).astype(int)).predict_proba(Xte)[:,1]
        preds[fname]=te_df
    for f in preds: preds[f]["ens"]=(preds[f]["lgbm"].rank(pct=True)+preds[f]["ridge"].rank(pct=True))/2
    models=["lgbm","ridge","clf","ens"]
    filters={
        "all":lambda d,m:np.ones(len(d),dtype=bool),
        "score>0":lambda d,m:d[m]>0,
        "score>0.2":lambda d,m:d[m]>0.2,
        "score>0.4":lambda d,m:d[m]>0.4,
        "score>0.6":lambda d,m:d[m]>0.6,
        "score>0+idx>0":lambda d,m:(d[m]>0)&(d.idx_pct>0),
        "score>0+idx>1":lambda d,m:(d[m]>0)&(d.idx_pct>1),
        "score>0+idx>2":lambda d,m:(d[m]>0)&(d.idx_pct>2),
        "score>0+trend":lambda d,m:(d[m]>0)&((d.regime_up>0)|(d.regime_down>0)),
        "score>0+breadth>0.5":lambda d,m:(d[m]>0)&(d.breadth>0.5),
        "score>0+breadth>0.55":lambda d,m:(d[m]>0)&(d.breadth>0.55),
        "score>0+atr<5":lambda d,m:(d[m]>0)&(d.atr_pct<5),
        "score>0+turnover<8":lambda d,m:(d[m]>0)&(d.turnover<8),
        "score>0+heat>=5":lambda d,m:(d[m]>0)&(d.heat>=5),
        "score>0.2+idx>0":lambda d,m:(d[m]>0.2)&(d.idx_pct>0),
        "score>0.2+idx>1":lambda d,m:(d[m]>0.2)&(d.idx_pct>1),
        "score>0.4+idx>1":lambda d,m:(d[m]>0.4)&(d.idx_pct>1),
        "score>0+idx>0+breadth>0.5":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.5),
        "score>0+idx>0+breadth>0.55":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55),
        "score>0.2+idx>0+breadth>0.5":lambda d,m:(d[m]>0.2)&(d.idx_pct>0)&(d.breadth>0.5),
        "score>0.2+idx>0+breadth>0.55":lambda d,m:(d[m]>0.2)&(d.idx_pct>0)&(d.breadth>0.55),
        "score>0+idx>0+turnover<10":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.turnover<10),
        "score>0+idx>0+atr<5":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.atr_pct<5),
        "score>0+idx>0+atr<6":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.atr_pct<6),
        "score>0+idx>0+c3>0.3":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.c3_rank>0.3),
        "score>0+idx>0+breadth>0.55+turnover<10":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55)&(d.turnover<10),
        "ensemble>0+idx>0":lambda d,m:(((d["lgbm"].rank(pct=True)+d["ridge"].rank(pct=True))/2)>0)&(d.idx_pct>0),
        "score>0+idx>0+breadth>0.55+heat>=5":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55)&(d.heat>=5),
        "score>0+idx>0+breadth>0.55+atr<6":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55)&(d.atr_pct<6),
        "score>0+idx>0+breadth>0.55+c3>0.3":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55)&(d.c3_rank>0.3),
        "score>0+idx>0+breadth>0.6":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.6),
        "score>0+idx>0.5+breadth>0.55":lambda d,m:(d[m]>0)&(d.idx_pct>0.5)&(d.breadth>0.55),
        "score>0+idx>0+breadth>0.55+turnover<12":lambda d,m:(d[m]>0)&(d.idx_pct>0)&(d.breadth>0.55)&(d.turnover<12),
    }
    res=[]
    for model in models:
        for label,f in filters.items():
            sig={}
            for fname,te_df in preds.items():
                sub=te_df[f(te_df,model)]
                for day,g in sub.groupby("signal_date"):
                    g=g.sort_values(model,ascending=False).head(1)
                    if g.empty: continue
                    r=g.iloc[0]; sig[di[day]]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
            if not sig: continue
            out=simulate(days,mkt,sig,ShortConfig(hold_days=1,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            ex=[]
            for t in out["trades"]:
                ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                if ed not in idxopen or xd not in idxopen: continue
                ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
            ex=np.asarray(ex,dtype=float)
            res.append({"model":model,"filter":label,"signals":len(sig),"n":out["n_trades"],
                        "ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                        "raw_win":out["win_pct"],"cum":out["return_pct"],"mdd":out["max_drawdown_pct"],
                        "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    res.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["cum"] or -999)))
    print(json.dumps({"n_ge_80": [r for r in res if r["n"]>=80][:20], "n_ge_50":[r for r in res if r["n"]>=50][:20]},ensure_ascii=False,indent=2))
    (ROOT/"research/selection_lab/top1_winmax.json").write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__": raise SystemExit(main())
