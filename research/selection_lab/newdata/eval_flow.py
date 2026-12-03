#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate Tushare VIP flow/龙虎榜/北向 features."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/flow_gate_results.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes())
 fl=fl.rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl,on=["day","code"],how="left")
 RR._ensure(df)
 print("merged",len(df),"flow coverage",df.dc_net_rate.notna().mean(),flush=True)
 gates=list(RR.ALL_GATES); filters=list(RR.ALL_FILTERS); scores=["zb1","b1","rc1"]
 conds={
  "none":lambda d:np.ones(len(d),bool),
  "dc_net>0":lambda d:np.nan_to_num(d.dc_net_rate.values,nan=-9)>0,
  "main>0":lambda d:np.nan_to_num(d.main_rate.values,nan=-9)>0,
  "dc_elg>0":lambda d:np.nan_to_num(d.dc_elg.values,nan=-9)>0,
  "dc_lg>0":lambda d:np.nan_to_num(d.dc_lg.values,nan=-9)>0,
  "dc_sm<0":lambda d:np.nan_to_num(d.dc_sm.values,nan=9)<0,
  "dc_net>0&main>0":lambda d:(np.nan_to_num(d.dc_net_rate.values,nan=-9)>0)&(np.nan_to_num(d.main_rate.values,nan=-9)>0),
  "dc_net>5":lambda d:np.nan_to_num(d.dc_net_rate.values,nan=-9)>5,
  "main>5":lambda d:np.nan_to_num(d.main_rate.values,nan=-9)>5,
  "top_flag>0":lambda d:np.nan_to_num(d.top_flag.values,nan=0)>0,
  "top_flag==0":lambda d:np.nan_to_num(d.top_flag.values,nan=0)==0,
  "top_net>0":lambda d:np.nan_to_num(d.top_net.values,nan=-9)>0,
  "inst_net>0":lambda d:np.nan_to_num(d.inst_net.values,nan=-9)>0,
  "dc_net>0&top_flag==0":lambda d:(np.nan_to_num(d.dc_net_rate.values,nan=-9)>0)&(np.nan_to_num(d.top_flag.values,nan=0)==0),
  "dc_net>0&top_flag>0":lambda d:(np.nan_to_num(d.dc_net_rate.values,nan=-9)>0)&(np.nan_to_num(d.top_flag.values,nan=0)>0),
  "dc_net>0&inst_net>0":lambda d:(np.nan_to_num(d.dc_net_rate.values,nan=-9)>0)&(np.nan_to_num(d.inst_net.values,nan=-9)>0),
  "hk_ratio>1":lambda d:np.nan_to_num(d.hk_ratio.values,nan=-9)>1,
  "hk_ratio>3":lambda d:np.nan_to_num(d.hk_ratio.values,nan=-9)>3,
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
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
