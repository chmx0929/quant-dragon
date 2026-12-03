#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Train horizon-specific top1 models (T+1/T+2 excess) and simulate hold1/2."""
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
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]

def add_labels(df, days, mkt, idxopen):
    di={d:i for i,d in enumerate(days)}
    def one(r,h):
        i=di.get(str(r["signal_date"]))
        if i is None or i+h+1>=len(days): return np.nan,np.nan
        ed,xd=days[i+1],days[i+h+1]; c=str(r["code"])
        q0=(mkt.get(ed) or {}).get(c); q1=(mkt.get(xd) or {}).get(c)
        if not q0 or not q1: return np.nan,np.nan
        try:
            e=float(q0.get("open") or 0); x=float(q1.get("open") or 0)
            ie=idxopen.get(ed); ix=idxopen.get(xd)
            if e<=0 or x<=0 or not ie or not ix: return np.nan,np.nan
            return x/e-1, (x/e-1)-(ix/ie-1)
        except (TypeError,ValueError): return np.nan,np.nan
    for h in (1,2,3):
        vals=[one(r,h) for r in df.to_dict("records")]
        df[f"ret{h}"]=np.array([v[0] for v in vals])
        df[f"ex{h}"]=np.array([v[1] for v in vals])
    return df

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    mkt=pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}
    df=add_labels(df,days,mkt,idxopen)
    variants=[]
    for horizon in (1,2):
        target=f"ex{horizon}"
        for model_name in ("ridge","lgbm","mlp"):
            preds={}
            for fname,tr_end,ts,te in FOLDS:
                tr=df[(df.signal_date<=tr_end)&df[target].notna()]; te_df=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
                Xtr=tr[V5].astype(float).values; y=tr[target].astype(float).values; Xte=te_df[V5].astype(float).values
                if model_name=="ridge":
                    m=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(Xtr,y)
                elif model_name=="lgbm":
                    m=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,y)
                else:
                    m=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),MLPRegressor(hidden_layer_sizes=(32,16),alpha=1e-3,max_iter=500,random_state=7,early_stopping=True,validation_fraction=.15)).fit(Xtr,y)
                te_df["score"]=m.predict(Xte); preds[fname]=te_df
            for filt,label in [
                (lambda d: np.ones(len(d),dtype=bool),"all"),
                (lambda d: d["score"].values>0,"score>0"),
                (lambda d: d["score"].values>0.2,"score>0.2"),
                (lambda d: d["score"].values>0.4,"score>0.4"),
                (lambda d: (d["score"].values>0)&(d["regime_up"].values>0),"score>0+up"),
                (lambda d: (d["score"].values>0)&((d["regime_up"].values>0)|(d["regime_down"].values>0)),"score>0+trend"),
                (lambda d: (d["score"].values>0)&(d["idx_pct"].values>0),"score>0+idx>0"),
            ]:
                sig={}
                for fold,te_df in preds.items():
                    sub=te_df[filt(te_df)]
                    for day,g in sub.groupby("signal_date"):
                        g=g.sort_values("score",ascending=False).head(1)
                        if g.empty: continue
                        r=g.iloc[0]; sig[di[day]]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
                if not sig: continue
                out=simulate(days,mkt,sig,ShortConfig(hold_days=horizon,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
                # excess from simulated trades vs SSE
                ex=[]
                for t in out["trades"]:
                    ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                    if ed not in idxopen or xd not in idxopen: continue
                    ex.append(float(t["exit_price"])/float(t["entry_price"])-1 - (idxopen[xd]/idxopen[ed]-1))
                ex=np.asarray(ex,dtype=float)
                variants.append({"horizon":horizon,"model":model_name,"filter":label,"signals":len(sig),
                                 "cum_pct":out["return_pct"],"mdd_pct":out["max_drawdown_pct"],"n":out["n_trades"],
                                 "raw_win":out["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                                 "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    variants.sort(key=lambda x:-(x["cum_pct"] or -999))
    best=[v for v in variants if (v["ex_win"] or 0)>50]
    print(json.dumps({"best_win50":best[:15],"all":variants[:15]},ensure_ascii=False,indent=2))
    (ROOT/"research/selection_lab/top1_horizon_results.json").write_text(json.dumps(variants,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__": raise SystemExit(main())
