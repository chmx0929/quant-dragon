#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate horizon-2 Ridge top1 (score>0) per fold and save final model."""
from __future__ import annotations
import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd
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
    def ex2(r):
        i=di.get(str(r["signal_date"]));
        if i is None or i+3>=len(days): return np.nan
        ed,xd=days[i+1],days[i+3]; c=str(r["code"]); q0=(mkt.get(ed) or {}).get(c); q1=(mkt.get(xd) or {}).get(c)
        if not q0 or not q1: return np.nan
        try:
            e=float(q0.get("open") or 0); x=float(q1.get("open") or 0); ie=idxopen.get(ed); ix=idxopen.get(xd)
            if e<=0 or x<=0 or not ie or not ix: return np.nan
            return (x/e-1)-(ix/ie-1)
        except (TypeError,ValueError): return np.nan
    df["ex2"]=df.apply(ex2,axis=1)
    out={"folds":[]}; all_ex=[]; all_ret=[]
    for fname,tr_end,ts,te in FOLDS:
        tr=df[(df.signal_date<=tr_end)&df.ex2.notna()]; te_df=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy()
        m=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(tr[V5].astype(float),tr["ex2"].astype(float))
        te_df["score"]=m.predict(te_df[V5].astype(float)); sub=te_df[te_df.score>0]
        sig={}
        for day,g in sub.groupby("signal_date"):
            g=g.sort_values("score",ascending=False).head(1)
            if g.empty: continue
            r=g.iloc[0]; sig[di[day]]=[{"code":r["code"],"theme":r["theme"],"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
        sim=simulate(days,mkt,sig,ShortConfig(hold_days=3,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
        ex=[]
        for t in sim["trades"]:
            ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
            if ed not in idxopen or xd not in idxopen: continue
            ex.append(float(t["exit_price"])/float(t["entry_price"])-1 - (idxopen[xd]/idxopen[ed]-1))
        ex=np.asarray(ex,dtype=float); all_ex.extend(ex.tolist())
        out["folds"].append({"name":fname,"n":sim["n_trades"],"cum_pct":sim["return_pct"],"mdd_pct":sim["max_drawdown_pct"],
                             "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                             "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
    ex=np.asarray(all_ex); out["pooled"]={"n":len(ex),"ex_win":round(float((ex>0).mean())*100,1),"ex_mean":round(float(ex.mean())*100,3)}
    # final model on all labels
    tr=df[df.ex2.notna()]
    m=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(tr[V5].astype(float),tr["ex2"].astype(float))
    import joblib
    mp=ROOT/"data/models/selection_ridge_h2.joblib"
    joblib.dump({"model":m,"features":V5,"trained_through":str(df.signal_date.max()),"n_samples":int(len(tr)),
                 "target":"stock(T+1 open→T+3 open) − SSE同期","label":"h2_excess","feature_spec":"h2_v5 production-compatible"},
                mp)
    out["model"]=str(mp); out["note"]="hold3; score>0; max top1; no stop"
    (ROOT/"research/selection_lab/final_h2_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=2))

if __name__=="__main__": raise SystemExit(main())
