#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Grid deep+LLM gates/filters with 60min intraday rule; n>=80 target."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/intraday_grid.json"

def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 mp=pickle.loads((ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl").read_bytes())
 cols=["m_first","m_last","m_day","m_cp","m_vwap","m_range","m_vf","m_vl","m_hi"]
 arr={k:np.full(len(df),np.nan) for k in cols}
 for i,r in df.iterrows():
  v=mp.get((str(r.day),str(r.code)))
  if v is not None:
   for k,x in zip(cols,v): arr[k][i]=x
 for k in cols: df[k]=arr[k]
 RR._ensure(df)
 gates=list(RR.ALL_GATES); filters=list(RR.ALL_FILTERS); scores=["zb1","b1","p1","rc1"]
 conds={
  "none":lambda d:np.ones(len(d),bool),
  "vl>vf":lambda d:np.nan_to_num(d.m_vl.values,nan=-9)>np.nan_to_num(d.m_vf.values,nan=9),
  "vl>1.2vf":lambda d:np.nan_to_num(d.m_vl.values,nan=-9)>1.2*np.nan_to_num(d.m_vf.values,nan=9),
  "vl>1.5vf":lambda d:np.nan_to_num(d.m_vl.values,nan=-9)>1.5*np.nan_to_num(d.m_vf.values,nan=9),
  "vl>vf&day>0":lambda d:(np.nan_to_num(d.m_vl.values,nan=-9)>np.nan_to_num(d.m_vf.values,nan=9))&(np.nan_to_num(d.m_day.values,nan=-9)>0),
  "vl>vf&last>0":lambda d:(np.nan_to_num(d.m_vl.values,nan=-9)>np.nan_to_num(d.m_vf.values,nan=9))&(np.nan_to_num(d.m_last.values,nan=-9)>0),
  "vl>vf&cp>0.5":lambda d:(np.nan_to_num(d.m_vl.values,nan=-9)>np.nan_to_num(d.m_vf.values,nan=9))&(np.nan_to_num(d.m_cp.values,nan=-9)>0.5),
 }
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
     for cname,cf in conds.items():
      m=gm & fm & cf(df) & (np.nan_to_num(df[col].values,nan=-9)>0)
      if m.sum()<80: continue
      h=hash(m.tobytes())
      if h in seen: continue
      seen.add(h)
      try: r=L.evaluate(df,ctx,col,m,1,f"{vn}|{gate}|{filt}|{sc}|{cname}")
      except Exception: continue
      if r: out.append(r)
 out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in out[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
