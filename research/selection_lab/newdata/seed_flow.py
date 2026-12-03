#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""5-seed v3_regbal ensemble with 龙虎榜 top_flag==0 filter."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx()
 preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes())
 for s in (8,9,10,11):
  p=L.OUTDIR/f"preds_s{s}.pkl"
  if p.exists(): preds.update(pickle.loads(p.read_bytes()))
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl[["day","code","top_flag"]],on=["day","code"],how="left"); RR._ensure(df)
 # seed scores from raw preds, head1 (reg/prob)
 by={}
 for k,d in preds.items():
  if not k.startswith("v3_regbal__"): continue
  seed=k.split("__")[1].replace("s",""); fold=k.split("__")[-1]
  by.setdefault(seed,{}).setdefault(fold,[]).append(d)
 for seed,fmap in by.items():
  sc=np.full(len(df),np.nan)
  for fold,lst in fmap.items():
   idx=np.asarray(lst[0]["idx"],int)
   b=0.5*np.mean([x["reg"] for x in lst],0)[:,0]+0.5*(2*np.mean([x["prob"] for x in lst],0)[:,0]-1)
   m=np.isfinite(b)
   if m.sum()>5:
    med=np.median(b[m]); q1,q3=np.percentile(b[m],[25,75]); s=(q3-q1)/1.349
    if not np.isfinite(s) or s<=1e-9: s=np.nanstd(b[m])+1e-9
    sc[idx]=(b-med)/s
  df[f"_seed{seed}"]=sc
 seedcols=[c for c in df.columns if c.startswith("_seed")]
 ranks=[df.groupby("day")[c].rank(pct=True).values for c in seedcols]; df["_ens"]=np.nanmean(np.vstack(ranks),0)
 base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie") & (np.nan_to_num(df.top_flag.values,nan=0)==0)
 for c in seedcols+["_ens"]:
  m=base & (np.nan_to_num(df[c].values,nan=-9)>0)
  if m.sum()<80: continue
  r=L.evaluate(df,ctx,c,m,1,c)
  if r: print(c,"n",r["n"],"exwin",r["ex_win"],"cum",r["cum"],"mdd",r["mdd"],"folds",[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]])
if __name__=="__main__": main()
