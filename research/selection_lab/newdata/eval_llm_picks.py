#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate LLM Top1 picks alone and with gates."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/llm_pick_results.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 picks=json.loads((ROOT/"research/selection_lab/newdata/llm_picks.json").read_text(encoding="utf-8"))
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8"))
 mp=pickle.loads((ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl").read_bytes())
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["llm_day"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 # build signals map from picks; require row
 rmap={(str(r.day),str(r.code)):r for _,r in df.iterrows()}
 # configs masks
 configs={
  "llm_all": lambda d: True,
  "llm_gate_baseline": lambda d: float(d.idx_pct)>0 and float(d.breadth)>0.5,
  "llm_llm>0": lambda d: np.isfinite(d.llm_day) and d.llm_day>0,
  "llm_llm>0&vl>vf": lambda d: np.isfinite(d.llm_day) and d.llm_day>0 and np.isfinite(d.vl) and np.isfinite(d.vf) and d.vl>d.vf,
 }
 res=[]
 for name,fn in configs.items():
  sig={}
  for day,code in picks.items():
   r=rmap.get((day,code)); k=ctx.di.get(day)
   if r is None or k is None: continue
   if not fn(r): continue
   sig[k]=[{"code":code,"theme":r.theme,"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
  if not sig: continue
  tot=L.run_signals(ctx,sig,1)
  folds=[]
  for f,tr_end,ts,te in L.FOLDS:
   sm={k:v for k,v in sig.items() if ts<=ctx.rows_days[k]<=te}
   folds.append({"name":f,**L.run_signals(ctx,sm,1)})
  res.append({"name":name,"n":tot["n"],"ex_win":tot["ex_win"],"cum":tot["cum"],"mdd":tot["mdd"],"raw_win":tot["raw_win"],"folds":folds})
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
