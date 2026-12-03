#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate LLM daily news scores on deep+LLM configs."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/llm_gate_results.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 sc=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8"))
 df["llm_score"]=df.day.map(lambda d: sc.get(str(d),np.nan))
 # 60min features
 mp=pickle.loads((ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl").read_bytes())
 def mval(d,c): return mp.get((str(d),str(c)))
 df["vl"]=[ (mval(r.day,r.code) or [None]*9)[7] for _,r in df.iterrows()]
 df["vf"]=[ (mval(r.day,r.code) or [None]*9)[6] for _,r in df.iterrows()]
 RR._ensure(df)
 gates=list(RR.ALL_GATES); filters=list(RR.ALL_FILTERS); scores=["zb1","b1","p1","rc1"]
 conds={
  "llm>0":lambda d:np.nan_to_num(d.llm_score.values,nan=-9)>0,
  "llm>=1":lambda d:np.nan_to_num(d.llm_score.values,nan=-9)>=1,
  "llm>=2":lambda d:np.nan_to_num(d.llm_score.values,nan=-9)>=2,
  "llm>0&vl>vf":lambda d:(np.nan_to_num(d.llm_score.values,nan=-9)>0)&(np.nan_to_num(d.vl.values,nan=-9)>np.nan_to_num(d.vf.values,nan=9)),
  "llm>=1&vl>vf":lambda d:(np.nan_to_num(d.llm_score.values,nan=-9)>=1)&(np.nan_to_num(d.vl.values,nan=-9)>np.nan_to_num(d.vf.values,nan=9)),
 }
 res=[]; seen=set()
 for vn in variants:
  for gate in gates:
   try: gm=RR.gate_mask_any(df,gate)
   except Exception: continue
   for filt in filters:
    try: fm=RR.filter_mask_any(df,filt)
    except Exception: continue
    for s in scores:
     col=f"{vn}_{s}"
     if col not in df.columns: continue
     for cn,cf in conds.items():
      m=gm&fm&cf(df)&(np.nan_to_num(df[col].values,nan=-9)>0)
      if m.sum()<80: continue
      h=hash(m.tobytes())
      if h in seen: continue
      seen.add(h)
      try: r=L.evaluate(df,ctx,col,m,1,f"{vn}|{gate}|{filt}|{s}|{cn}")
      except Exception: continue
      if r: res.append(r)
 res.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in res[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
