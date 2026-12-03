#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Top1/day, max hold 3: model x filter x hold_days, with SSE excess win."""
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
FULL=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","streak","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    mkt=pickle.loads(CACHE.read_bytes())
    # SSE index opens
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}
    preds={}
    for fname,tr_end,ts,te in FOLDS:
        tr=df[df.signal_date<=tr_end]; te_df=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
        Xtr=tr[V5].astype(float).values; y=tr["excess"].values; Xte=te_df[V5].astype(float).values
        te_df["lgbm"]=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,y).predict(Xte)
        te_df["ridge"]=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(Xtr,y).predict(Xte)
        te_df["clf"]=LGBMClassifier(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,(y>0).astype(int)).predict_proba(Xte)[:,1]
        te_df["full"]=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(tr[FULL].astype(float),y).predict(te_df[FULL].astype(float))
        te_df["rule"]=te_df["c3_rank"].astype(float)
        preds[fname]=(te_df,ts,te)
    # daily breadth from market
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    variants=[]
    models=["lgbm","ridge","clf","full","rule"]
    filters={
        "all": lambda d,dm: np.ones(len(d),dtype=bool),
        "score>0": lambda d,dm: d[dm].values>0,
        "score>0.2": lambda d,dm: d[dm].values>0.2,
        "score>0.4": lambda d,dm: d[dm].values>0.4,
        "score>0.6": lambda d,dm: d[dm].values>0.6,
        "score>0+trend": lambda d,dm: (d[dm].values>0)&((d["regime_up"].values>0)|(d["regime_down"].values>0)),
        "score>0+idx>0": lambda d,dm: (d[dm].values>0)&(d["idx_pct"].values>0),
        "score>0.4+idx>-1": lambda d,dm: (d[dm].values>0.4)&(d["idx_pct"].values>-1),
        "breadth>0.5": lambda d,dm: np.array([breadth.get(x,0)>0.5 for x in d["signal_date"].values]),
    }
    for model in models:
        for fname,f in filters.items():
            sig={}; picked=[]
            for fold,(te_df,ts,te) in preds.items():
                sub=te_df[f(te_df,model)].copy()
                for day,g in sub.groupby("signal_date"):
                    g=g.sort_values(model,ascending=False).head(1)
                    if g.empty: continue
                    r=g.iloc[0]; sig[di[day]]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
                    picked.append(r)
            if not sig: continue
            for hold in (1,2,3):
                out=simulate(days,mkt,sig,ShortConfig(hold_days=hold,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
                ex=[]
                for t in out["trades"]:
                    ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                    if ed not in idxopen or xd not in idxopen: continue
                    sret=float(t["exit_price"])/float(t["entry_price"])-1
                    iret=idxopen[xd]/idxopen[ed]-1
                    ex.append(sret-iret)
                ex=np.asarray(ex,dtype=float)
                variants.append({"model":model,"filter":fname,"hold":hold,"signals":len(sig),
                                 "cum_pct":out["return_pct"],"mdd_pct":out["max_drawdown_pct"],
                                 "n":out["n_trades"],"raw_win":out["win_pct"],"mean_ret":out["mean_trade_pct"],
                                 "ex_n":len(ex),"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                                 "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    variants.sort(key=lambda x:-(x["cum_pct"] or -999))
    best=[v for v in variants if (v["ex_win"] or 0)>50]
    print(json.dumps({"best_win50":best[:20],"all":variants[:20]},ensure_ascii=False,indent=2))
    (ROOT/"research/selection_lab/top1_exit_sweep.json").write_text(json.dumps(variants,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__": raise SystemExit(main())
