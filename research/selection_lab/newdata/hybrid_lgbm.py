#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LGBM score + deep score hybrid evaluation (diagnostic; LGBM baseline)."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
import joblib
def main():
 d=pickle.loads((ROOT/"research/selection_lab/rows_prod.pkl").read_bytes()); rows=[r for day in sorted(d["rows"]) for r in d["rows"][day]]
 b=joblib.load(ROOT/"data/models/excess_ridge_prod.joblib"); feats=b["features"]
 X=np.asarray([[float(r.get(f) if r.get(f) is not None else np.nan) for f in feats] for r in rows],float)
 p=b["model"].predict(X)
 lgb={}
 for r,pv in zip(rows,p): lgb[(str(r["signal_date"]),str(r["code"]))]=float(pv)
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 df["lgb"]=[lgb.get((str(r.day),str(r.code)),np.nan) for _,r in df.iterrows()]
 df["_lgb_rank"]=df.groupby("day")["lgb"].rank(pct=True).values
 df["_deep_rank"]=df.groupby("day")["v3_regbal_zb1"].rank(pct=True).values
 base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie")
 res=[]
 for w in [0,0.2,0.3,0.4,0.5,0.6,0.8,1.0]:
  df["_sc"]=w*df._deep_rank.values+(1-w)*df._lgb_rank.values
  m=base & np.isfinite(df._sc.values)
  if m.sum()<80: continue
  r=L.evaluate(df,ctx,"_sc",m,1,f"w{w}")
  if r: res.append(r)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
