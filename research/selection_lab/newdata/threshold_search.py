#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Focused threshold search around n82 61.0% combined candidate."""
from __future__ import annotations
import json,pickle,sys,itertools
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/threshold_search.json"
def load(p):
 try: return pickle.loads(Path(p).read_bytes())
 except Exception: return {}
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8"))
 mn=load(ROOT/"research/selection_lab/newdata/major_news_daily.pkl"); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["mnpol"]=df.day.map(lambda d:(mn.get(str(d)) or {}).get("policy",0)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 base_gate=RR.gate_mask_any(df,"gate_all")
 # candidate filters/scores
 out=[]
 for filt in ["f_no_chase_mom3","f_no_chase5","f_all"]:
  fm=RR.filter_mask_any(df,filt)
  for vn,sc in [("v3_regbal","zb1"),("v3_regbal","b1"),("v3_regbal","rc1"),("v3_roll12","rc1"),("v3_roll12","b1")]:
   col=f"{vn}_{sc}"
   if col not in df.columns: continue
   sv=df[col].values
   for tscore in [0.0,0.2,0.5,0.8]:
    for tllm in [0,1]:
     for tcv in [0,1,2]:
      for tvr in [1.0,1.2,1.5]:
       m=base_gate & fm & (np.nan_to_num(sv,nan=-9)>tscore)
       m &= np.nan_to_num(df.llm.values,nan=-9)>=tllm
       m &= df.cvpol.values>=tcv
       m &= np.nan_to_num(df.vl.values,nan=-9)>tvr*np.nan_to_num(df.vf.values,nan=9)
       if m.sum()<80: continue
       try: r=L.evaluate(df,ctx,col,m,1,"")
       except Exception: continue
       if not r: continue
       if r["n"]<80: continue
       r["params"]={"filt":filt,"score":col,"tscore":tscore,"tllm":tllm,"tcv":tcv,"tvr":tvr}
       out.append(r)
 out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"params":r["params"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in out[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
