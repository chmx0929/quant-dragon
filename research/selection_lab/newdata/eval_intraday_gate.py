#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test 60min intraday features on best deep+LLM config."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/intraday_gate.json"

def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 mp=pickle.loads((ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl").read_bytes())
 def get(d,c): return mp.get((str(d),str(c)))
 cols=["m_first","m_last","m_day","m_cp","m_vwap","m_range","m_vf","m_vl","m_hi"]
 arr={k:np.full(len(df),np.nan) for k in cols}
 for i,r in df.iterrows():
  v=get(r.day,r.code)
  if v is not None:
   for k,x in zip(cols,v): arr[k][i]=x
 for k in cols: df[k]=arr[k]
 base=R.L.gate_mask(df,"gate_baseline") & R.L.filter_mask(df,"f_no_zombie") & (df["v3_regbal_zb1"].values>0)
 conds={
  "none":lambda d:np.ones(len(d),bool),
  "m_first>0":lambda d:np.nan_to_num(d.m_first.values,nan=-9)>0,
  "m_last>0":lambda d:np.nan_to_num(d.m_last.values,nan=-9)>0,
  "m_day>0":lambda d:np.nan_to_num(d.m_day.values,nan=-9)>0,
  "m_cp>0.5":lambda d:np.nan_to_num(d.m_cp.values,nan=-9)>0.5,
  "m_vwap>0":lambda d:np.nan_to_num(d.m_vwap.values,nan=-9)>0,
  "m_first>0&m_last>0":lambda d:(np.nan_to_num(d.m_first.values,nan=-9)>0)&(np.nan_to_num(d.m_last.values,nan=-9)>0),
  "m_first>0&cp>0.5":lambda d:(np.nan_to_num(d.m_first.values,nan=-9)>0)&(np.nan_to_num(d.m_cp.values,nan=-9)>0.5),
  "m_range<0.03":lambda d:np.nan_to_num(d.m_range.values,nan=9)<0.03,
  "m_vl>m_vf":lambda d:np.nan_to_num(d.m_vl.values,nan=-9)>np.nan_to_num(d.m_vf.values,nan=9),
 }
 res=[]
 for name,f in conds.items():
  m=base & f(df)
  if m.sum()<10: continue
  r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,name)
  if r: res.append(r)
 res.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in res],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
