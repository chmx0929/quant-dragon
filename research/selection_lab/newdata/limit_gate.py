#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Limit-up / KPL filters around n80 candidate."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/limit_gate.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 lm=pickle.loads((ROOT/"research/selection_lab/newdata/limit_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl[["day","code","top_flag"]],on=["day","code"],how="left").merge(lm,on=["day","code"],how="left"); RR._ensure(df)
 res=[]
 for gate in ["gate_baseline","gate_all","gate_looser"]:
  for filt in ["f_no_zombie","f_all","f_no_chase5"]:
   try: m0=RR.gate_mask_any(df,gate)&RR.filter_mask_any(df,filt)&(np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
   except Exception: continue
   conds={"none":np.ones(len(df),bool),"lim_up==0":np.nan_to_num(df.lim_up.values,nan=0)==0,"lim_up>0":np.nan_to_num(df.lim_up.values,nan=0)>0,"kpl_flag==0":np.nan_to_num(df.kpl_flag.values,nan=0)==0,"kpl_flag>0":np.nan_to_num(df.kpl_flag.values,nan=0)>0,"lim_down>0":np.nan_to_num(df.lim_down.values,nan=0)>0}
   for cn,c in conds.items():
    m=m0&c&(np.nan_to_num(df.top_flag.values,nan=0)==0)
    if m.sum()<80: continue
    try: r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,f"{gate}|{filt}|{cn}")
    except Exception: continue
    if r and r["n"]>=80: res.append(r)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res[:15]],ensure_ascii=False,indent=2))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
