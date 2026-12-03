#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Top1/day, max hold 3: threshold/regime/model sweep."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
from lightgbm import LGBMRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.neural_network import MLPRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
V5=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FULL=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","streak","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]

def met(x):
    x=np.asarray(x,dtype=float)
    return {"n":int(len(x)),"mean_pct":round(float(x.mean())*100,3),"hit_pct":round(float((x>0).mean())*100,1)} if len(x) else {"n":0}

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    preds={}   # (model, fold) -> dict day->df
    models=["lgbm_v5","ridge_v5","mlp_v5","lgbm_full","rule"]
    for fname,tr_end,ts,te in FOLDS:
        tr=df[df.signal_date<=tr_end]; te_df=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
        out={}
        Xtr=tr[V5].astype(float).values; y=tr["excess"].values; Xte=te_df[V5].astype(float).values
        l=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,y)
        te_df["lgbm_v5"]=l.predict(Xte)
        r=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(Xtr,y)
        te_df["ridge_v5"]=r.predict(Xte)
        mlp=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),MLPRegressor(hidden_layer_sizes=(32,16),alpha=1e-3,max_iter=500,random_state=7,early_stopping=True,validation_fraction=.15)).fit(Xtr,y)
        te_df["mlp_v5"]=mlp.predict(Xte)
        lf=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(tr[FULL].astype(float),y)
        te_df["lgbm_full"]=lf.predict(te_df[FULL].astype(float))
        te_df["rule"]=te_df["c3_rank"].astype(float)
        preds[fname]=(te_df,ts,te)
    # row map for excess
    rowmap={(str(r["signal_date"]),str(r["code"])):float(r["excess"]) for r in df.to_dict("records")}
    mkt=pickle.loads(CACHE.read_bytes())
    variants=[]
    for model in models:
        for filt,label in [
            (lambda d: np.ones(len(d),dtype=bool),"all"),
            (lambda d: d[model].values>0,"score>0"),
            (lambda d: d[model].values>0.2,"score>0.2"),
            (lambda d: d[model].values>0.4,"score>0.4"),
            (lambda d: d[model].values>0.6,"score>0.6"),
            (lambda d: (d[model].values>0)&(d["regime_up"].values>0),"score>0+up"),
            (lambda d: (d[model].values>0)&((d["regime_up"].values>0)|(d["regime_down"].values>0)),"score>0+trend"),
            (lambda d: (d[model].values>0)&(d["idx_pct"].values>0),"score>0+idx>0"),
            (lambda d: (d[model].values>0.4)&(d["idx_pct"].values>-1),"score>0.4+idx>-1"),
        ]:
            signals={}; picked=[]
            for fname,(te_df,ts,te) in preds.items():
                te_df=te_df.copy(); mask=filt(te_df); sub=te_df[mask]
                for day,g in sub.groupby("signal_date"):
                    g=g.sort_values(model,ascending=False).head(1)
                    if g.empty: continue
                    r=g.iloc[0]; signals[di[day]]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
                    picked.append(r)
            if not signals: continue
            out=simulate(days,mkt,signals,ShortConfig(hold_days=3,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            # trade excess: match entry_date+code? use signal date map via trade keys
            ex=[]; keys=list(out["trades"][0].keys()) if out["trades"] else []
            for t in out["trades"]:
                sd=str(t.get("signal_date") or t.get("entry_date") or "")
                ex.append(rowmap.get((sd,str(t.get("code"))),np.nan))
            ex=[v for v in ex if not (isinstance(v,float) and math.isnan(v))]
            variants.append({"model":model,"filter":label,"signals":len(signals),"picks":len(picked),
                             "return_pct":out["return_pct"],"mdd_pct":out["max_drawdown_pct"],
                             "n_trades":out["n_trades"],"win_pct":out["win_pct"],"mean_trade_pct":out["mean_trade_pct"],
                             "excess_n":len(ex),"excess_win_pct":round(float((np.array(ex)>0).mean())*100,1) if ex else None,
                             "excess_mean_pct":round(float(np.mean(ex))*100,3) if ex else None,
                             "trade_keys":keys})
    variants.sort(key=lambda x:(-(x["return_pct"] or -999), -(x["win_pct"] or 0)))
    print(json.dumps({"best":variants[:15],"all":[v for v in variants if v["model"]=="lgbm_v5"]},ensure_ascii=False,indent=2))
    (ROOT/"research/selection_lab/top1_sweep.json").write_text(json.dumps(variants,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__": raise SystemExit(main())
