#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deep + flow rank blend under top_flag==0."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/flow_blend.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl,on=["day","code"],how="left"); RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 df["_deep"]=df.groupby("day")["v3_regbal_zb1"].rank(pct=True).values
 res=[]
 for flag in (True,False):
  for col in ["dc_net_rate","main_rate","dc_elg","dc_lg","dc_sm","hk_ratio"]:
   if col not in df: continue
   fr=df.groupby("day")[col].rank(pct=True).values
   for w in (0.1,0.2,0.3,0.5,0.7,1.0,-0.1,-0.2,-0.3,-0.5):
    df["_sc"]=df._deep.values+w*fr
    m=base.copy()
    if flag: m &= (np.nan_to_num(df.top_flag.values,nan=0)==0)
    m &= np.isfinite(df._sc.values)
    if m.sum()<80: continue
    try: r=L.evaluate(df,ctx,"_sc",m,1,f"{'notop' if flag else 'all'}|{col}|w{w}")
    except Exception: continue
    if r and r["n"]>=80: res.append(r)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res[:20]],ensure_ascii=False,indent=2))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
