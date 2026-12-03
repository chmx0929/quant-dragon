#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selection v5: production-compatible feature subset (no streak/theme aggregates)."""
from __future__ import annotations

import json, math, pickle
from pathlib import Path
import numpy as np, pandas as pd

OUT = Path(__file__).resolve().parent
ROWS = OUT / "rows_prod.pkl"
FOLDS = [("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]
FEATS = ["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]


def met(x):
    x=np.asarray([v for v in x if v is not None and math.isfinite(float(v))],dtype=float)
    if not len(x): return {"n":0}
    mu=float(x.mean()); sd=float(x.std(ddof=1)) if len(x)>1 else 0
    return {"n":len(x),"mean_pct":round(mu*100,3),"hit_pct":round(float((x>0).mean())*100,1),"t":round(mu/(sd/math.sqrt(len(x))),2) if sd>0 else None}


def main():
    obj=pickle.loads(ROWS.read_bytes()); df=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"]=df["signal_date"].astype(str)
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMRegressor
    out={"features":FEATS,"folds":[],"pooled":{}}; pool={}
    for name,tr_end,ts,te in FOLDS:
        tr=df[df.signal_date<=tr_end].copy(); test=df[(df.signal_date>=ts)&(df.signal_date<=te)].copy().reset_index(drop=True)
        Xtr=tr[FEATS].astype(float).values; y=tr["excess"].values; Xte=test[FEATS].astype(float).values
        r=make_pipeline(SimpleImputer(strategy="median"),StandardScaler(),Ridge(alpha=200)).fit(Xtr,y)
        test["ridge"]=r.predict(Xte)
        l=LGBMRegressor(n_estimators=300,learning_rate=.025,num_leaves=15,min_child_samples=50,reg_lambda=10,subsample=.8,colsample_bytree=.8,random_state=7,n_jobs=2,verbosity=-1).fit(Xtr,y)
        test["lgbm"]=l.predict(Xte); test["rule"]=test["c3_rank"].astype(float)
        test["blend"]=test[["rule","lgbm"]].rank(pct=True).mean(axis=1)
        f={"name":name,"train":[str(tr.signal_date.min()),str(tr.signal_date.max())],"test":[str(test.signal_date.min()),str(test.signal_date.max())],"models":{}}
        for n in ("rule","ridge","lgbm","blend"):
            for k in (1,3):
                picks=[]
                for _,g in test.groupby("signal_date"): picks.extend(g.sort_values(n,ascending=False).head(k).to_dict("records"))
                p=pd.DataFrame(picks); mm=met(p["excess"].values); f["models"][f"{n}_top{k}"]=mm
                pool.setdefault(f"{n}_top{k}",[]).extend(p["excess"].tolist())
        out["folds"].append(f)
    for k,v in pool.items(): out["pooled"][k]=met(v)
    (OUT/"selection_v5_results.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return 0

if __name__=="__main__": raise SystemExit(main())
