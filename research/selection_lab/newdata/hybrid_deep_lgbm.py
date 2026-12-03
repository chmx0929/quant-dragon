#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Blend v3 deep + PIT LGBM OOS."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/hybrid_deep_lgbm.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 lg=pd.read_pickle(ROOT/"research/selection_lab/newdata/lgbm_oos_scores.pkl")
 df=df.merge(lg,on=["day","code"],how="left")
 df["_dr"]=df.groupby("day")["v3_regbal_zb1"].rank(pct=True).values
 df["_lr"]=df.groupby("day")["_lgb_oos"].rank(pct=True).values
 base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie")
 res=[]
 for w in [0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,1.0]:
  df["_sc"]=w*df._dr.values+(1-w)*df._lr.values
  m=base & np.isfinite(df._sc.values)
  if m.sum()<80: continue
  r=L.evaluate(df,ctx,"_sc",m,1,f"w{w}")
  if r: res.append(r)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res],ensure_ascii=False,indent=2))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
