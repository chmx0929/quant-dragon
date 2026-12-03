#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rank-ensemble deep scores under best LLM/CCTV/60min condition."""
from __future__ import annotations
import json,pickle,sys,itertools
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
def load(p):
 try: return pickle.loads(Path(p).read_bytes())
 except Exception: return {}
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3")
 base &= (np.nan_to_num(df.llm.values,nan=-9)>=1) & (df.cvpol.values>=1) & (np.nan_to_num(df.vl.values,nan=-9)>np.nan_to_num(df.vf.values,nan=9))
 cols=["v3_regbal_zb1","v3_roll12_rc1","v3_cls_zb1","v3_combo_zb1","v3_base_zb1","v3_regbal_rc1"]
 cols=[c for c in cols if c in df.columns]
 # rank per day for each score
 ranks={}
 for c in cols:
  ranks[c]=df.groupby("day")[c].rank(pct=True).values
 combos=[]
 for r in range(1,len(cols)+1):
  for ks in itertools.combinations(cols,r):
   name="+".join(k.replace("v3_","").replace("_zb1","").replace("_rc1","") for k in ks)
   sc=np.nanmean(np.vstack([ranks[k] for k in ks]),0)
   df["_ens"]=sc
   m=base & (np.nan_to_num(sc,nan=-9)>0)
   if m.sum()<80: continue
   try: out=L.evaluate(df,ctx,"_ens",m,1,name)
   except Exception: continue
   if out and out["n"]>=80: combos.append(out)
 combos.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 print(json.dumps([{"name":x["name"],"n":x["n"],"ex_win":x["ex_win"],"cum":x["cum"],"mdd":x["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in x["folds"]]} for x in combos[:15]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
