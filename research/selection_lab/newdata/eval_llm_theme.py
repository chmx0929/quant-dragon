#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate LLM theme choice: pick best deep candidate within chosen theme."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/llm_theme_results.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 themes=json.loads((ROOT/"research/selection_lab/newdata/llm_theme_cache.json").read_text(encoding="utf-8"))
 RR._ensure(df)
 base_gate=RR.gate_mask_any(df,"gate_baseline") | RR.gate_mask_any(df,"gate_all")
 fm=RR.filter_mask_any(df,"f_no_chase5")
 rmap={(str(r.day),str(r.code)):r for _,r in df.iterrows()}
 # build candidates per day/theme
 by={}
 for _,r in df.iterrows():
  if r.fold is None: continue
  by.setdefault(str(r.day),{}).setdefault(str(r.theme),[]).append(r)
 sigs={}
 for day,th in themes.items():
  if th not in by.get(day,{}): continue
  sub=sorted(by[day][th],key=lambda r:-(r.get("v3_regbal_zb1") if np.isfinite(r.get("v3_regbal_zb1")) else -9))
  if not sub: continue
  r=sub[0]; k=ctx.di.get(day)
  if k is None: continue
  sigs[k]=[{"code":str(r.code),"theme":str(r.theme),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}]
 print("signals",len(sigs),flush=True)
 res=[]
 def eval_mask(name,mask):
  sm={k:v for k,v in sigs.items() if mask(ctx.rows_days[k],v[0])}
  if not sm: return
  tot=L.run_signals(ctx,sm,1)
  folds=[]
  for f,tr_end,ts,te in L.FOLDS:
   ss={k:v for k,v in sm.items() if ts<=ctx.rows_days[k]<=te}
   folds.append({"name":f,**L.run_signals(ctx,ss,1)})
  res.append({"name":name,"n":tot["n"],"ex_win":tot["ex_win"],"cum":tot["cum"],"mdd":tot["mdd"],"raw_win":tot["raw_win"],"folds":folds})
 eval_mask("theme",lambda d,v:True)
 eval_mask("theme_gate",lambda d,v: bool(base_gate[ctx.di[d]]) if ctx.di.get(d) is not None else False)
 eval_mask("theme_gate_fnochase",lambda d,v: bool(base_gate[ctx.di[d]] and fm[ctx.di[d]]) if ctx.di.get(d) is not None else False)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps(res,ensure_ascii=False,indent=2)[:8000])
if __name__=="__main__": main()
