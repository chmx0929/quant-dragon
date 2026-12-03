#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate LLM binary buy/skip gate."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 RR._ensure(df)
 gate=json.loads((ROOT/"research/selection_lab/newdata/llm_binary_cache.json").read_text(encoding="utf-8"))
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 sig=E.top1_signals(df,ctx,"v3_regbal_zb1",base)
 # filter by LLM
 for label,fn in [("all",lambda d:True),("buy",lambda d:gate.get(d)==1),("skip",lambda d:gate.get(d)==0)]:
  sm={k:v for k,v in sig.items() if fn(ctx.rows_days[k])}
  if not sm: continue
  out=E.run_signals(ctx,sm,1)
  folds=[]
  for f,tr_end,ts,te in L.FOLDS:
   ss={k:v for k,v in sm.items() if ts<=ctx.rows_days[k]<=te}
   folds.append({"name":f,**L.run_signals(ctx,ss,1)})
  print(label,"n",out["n"],"exwin",out["ex_win"],"cum",out["cum"],"mdd",out["mdd"],"folds",[(x["name"],x["n"],x["ex_win"]) for x in folds])
if __name__=="__main__": main()
