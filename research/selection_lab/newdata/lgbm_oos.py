#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fair PIT LGBM OOS baseline with same 18 features."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
import joblib
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep")); sys.path.insert(0,str(ROOT))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
import lightgbm as lgb
OUT=ROOT/"research/selection_lab/newdata/lgbm_oos.json"
def main():
 d=pickle.loads((ROOT/"research/selection_lab/rows_prod.pkl").read_bytes())
 rows=[]
 for day in sorted(d["rows"]):
  for r in d["rows"][day]:
   rr=dict(r); rr["day"]=str(r.get("signal_date")); rows.append(rr)
 df=pd.DataFrame(rows)
 b=joblib.load(ROOT/"data/models/excess_ridge_prod.joblib"); feats=b["features"]
 df["ex1"]=df["excess"]  # rows_prod excess = relative SSE for h1
 print("rows",len(df),"date",df.day.min(),df.day.max(),"ex1",df.ex1.notna().mean(),flush=True)
 panel=L.load_panel(); df2=L.cand_frame(panel); ctx=E.Ctx()
 # map row scores into df2
 preds=np.full(len(df2),np.nan)
 for fold,tr_end,ts,te in L.FOLDS:
  tr=df[(df.day<=tr_end)&df.ex1.notna()]
  te_mask=(df2.day>=ts)&(df2.day<=te)
  if len(tr)<100: continue
  X=tr[feats].astype(float).values; y=tr.ex1.values
  mdl=lgb.LGBMRegressor(n_estimators=300,learning_rate=0.03,num_leaves=15,min_child_samples=30,subsample=0.8,colsample_bytree=0.8,random_state=7,verbose=-1)
  mdl.fit(X,y)
  Xt=df2.loc[te_mask,feats].astype(float).values
  preds[te_mask.values]=mdl.predict(Xt)
 df2["_lgb_oos"]=preds
 df2[["day","code","_lgb_oos"]].to_pickle(ROOT/"research/selection_lab/newdata/lgbm_oos_scores.pkl")
 # evaluate top1 with gate / no gate
 res=[]
 for name,mask in [("gate",RR.gate_mask_any(df2,"gate_baseline")),("all",np.ones(len(df2),bool)),("gate_f",RR.gate_mask_any(df2,"gate_baseline")&RR.filter_mask_any(df2,"f_no_zombie"))]:
  m=mask&np.isfinite(df2._lgb_oos.values)
  if m.sum()<80: continue
  r=L.evaluate(df2,ctx,"_lgb_oos",m,1,name)
  if r: res.append(r)
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res],ensure_ascii=False,indent=2))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
