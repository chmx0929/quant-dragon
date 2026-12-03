#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproduce v5 walk-forward selection and portfolio simulation."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
FEATS=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]

def met(x):
    x=np.asarray(x,dtype=float)
    return {"n":int(len(x)),"mean_pct":round(float(x.mean())*100,3),"hit_pct":round(float((x>0).mean())*100,1),"sum_pct":round(float(x.sum())*100,1)}

def main():
    obj=pickle.loads(ROWS.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); df["signal_date"]=df["signal_date"].astype(str)
    signals={}; picks=[]; fold_stats={}
    for fname,tr_end,ts,te in FOLDS:
        tr=df[df.signal_date<=tr_end]; test=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
        m=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(tr[FEATS].astype(float),tr["excess"].values)
        test["score"]=m.predict(test[FEATS].astype(float))
        fp=[]
        for day,g in test.groupby("signal_date"):
            g=g.sort_values("score",ascending=False).head(3)
            k=di[day]
            signals[k]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)} for _,r in g.iterrows()]
            fp.extend(g["stock_ret"].tolist()); picks.extend(g.to_dict("records"))
        fold_stats[fname]=met(fp)
    raw=met([r["stock_ret"] for r in picks])
    ex=met([r["excess"] for r in picks])
    mkt=pickle.loads(CACHE.read_bytes())
    out=simulate(days,mkt,signals,ShortConfig(hold_days=3,capital=1_000_000,max_positions=3,per_theme=1,stop_pct=0.0,exit_mode="open"))
    print(json.dumps({"folds":fold_stats,"raw":raw,"excess":ex,
                      "portfolio":{k:out[k] for k in ("return_pct","max_drawdown_pct","n_trades","win_pct","mean_trade_pct")},
                      "config":"hold3, max_positions3, per_theme1, stop0, open exit, fees included"},ensure_ascii=False,indent=2))

if __name__=="__main__": raise SystemExit(main())
