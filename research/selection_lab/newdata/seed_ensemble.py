#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""5-seed v3_regbal ensemble under best LLM/CCTV/60min condition."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
def load(p):
 try: return pickle.loads(Path(p).read_bytes())
 except Exception: return {}
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx()
 preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes())
 for s in (8,9,10,11):
  p=L.OUTDIR/f"preds_s{s}.pkl"
  if p.exists():
   d=pickle.loads(p.read_bytes()); preds.update(d)
 print("pred keys",len(preds),flush=True)
 variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 # seed columns
 seedcols=[c for c in df.columns if c.startswith("v3_regbal_zb1") or c.startswith("v3_regbal_r1")]
 print("seed cols",seedcols,flush=True)
 # rank ens of seed zb1 columns (attach_preds creates only v3_regbal_zb1? include seed-specific if created)
 # build seed-specific scores from raw preds manually
 by={}
 for k,d in preds.items():
  if not k.startswith("v3_regbal__"): continue
  parts=k.split("__"); seed=parts[1].replace("s",""); fold=parts[-1]
  by.setdefault(seed,{}).setdefault(fold,[]).append(d)
 for seed,fmap in by.items():
  sc=np.full(len(df),np.nan)
  for fold,lst in fmap.items():
   idx=np.asarray(lst[0]["idx"],int); b=0.5*np.mean([x["reg"] for x in lst],0)[:,0]+0.5*(2*np.mean([x["prob"] for x in lst],0)[:,0]-1)
   # z per fold
   m=np.zeros(len(df),bool); m[idx]=True
   sub=b[np.isfinite(b)]
   if len(sub)>5:
    med=np.median(sub); q1,q3=np.percentile(sub,[25,75]); s=(q3-q1)/1.349
    if not np.isfinite(s) or s<=1e-9: s=np.nanstd(sub)+1e-9
    z=(b-med)/s; sc[idx]=z
  df[f"_seed{seed}"]=sc; print("seed",seed,"non-null",np.isfinite(sc).sum(),flush=True)
 seedcols=[c for c in df.columns if c.startswith("_seed")]
 ranks=[df.groupby("day")[c].rank(pct=True).values for c in seedcols]
 ens=np.nanmean(np.vstack(ranks),0); df["_ens"]=ens
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df.llm.values,nan=-9)>=1) & (df.cvpol.values>=1) & (np.nan_to_num(df.vl.values,nan=-9)>np.nan_to_num(df.vf.values,nan=9))
 for c in seedcols+["_ens"]:
  m=base & (np.nan_to_num(df[c].values,nan=-9)>0)
  if m.sum()<80: continue
  r=L.evaluate(df,ctx,c,m,1,c)
  if r: print(c,"n",r["n"],"exwin",r["ex_win"],"cum",r["cum"],"mdd",r["mdd"],"folds",[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]])
if __name__=="__main__": main()
