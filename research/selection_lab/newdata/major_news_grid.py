#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Grid deep+LLM gates/filters with major-news policy threshold; n>=80 target."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/major_news_grid.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 nd=pickle.loads((ROOT/"research/selection_lab/newdata/major_news_daily.pkl").read_bytes())
 def v(d,k,default=0): return (nd.get(str(d)) or {}).get(k,default)
 df["mn_policy"]=df.day.map(lambda d:v(d,"policy",0)); df["mn_strong"]=df.day.map(lambda d:v(d,"strong",0))
 RR._ensure(df)
 gates=list(RR.ALL_GATES); filters=list(RR.ALL_FILTERS); scores=["zb1","b1","p1","rc1"]; ths=[8,9,10,11]
 out=[]; seen=set()
 for vn in variants:
  for gate in gates:
   try: gm=RR.gate_mask_any(df,gate)
   except Exception: continue
   for filt in filters:
    try: fm=RR.filter_mask_any(df,filt)
    except Exception: continue
    for sc in scores:
     col=f"{vn}_{sc}"
     if col not in df.columns: continue
     for th in ths:
      m=gm & fm & (df.mn_policy.values>=th) & (np.nan_to_num(df[col].values,nan=-9)>0)
      if m.sum()<80: continue
      h=hash(m.tobytes())
      if h in seen: continue
      seen.add(h)
      try: r=L.evaluate(df,ctx,col,m,1,f"{vn}|{gate}|{filt}|{sc}|mn{th}")
      except Exception: continue
      if r: out.append(r)
 out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in out[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
