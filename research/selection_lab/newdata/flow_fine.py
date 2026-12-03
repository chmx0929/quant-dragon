#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fine flow conditions around n80 top_flag==0 candidate."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/flow_fine.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl,on=["day","code"],how="left"); RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0) & (np.nan_to_num(df.top_flag.values,nan=0)==0)
 res=[]
 def ev(name,m):
  if m.sum()<80: return
  try: r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,name)
  except Exception: return
  if r and r["n"]>=80: res.append(r)
 conds={
  "none":np.ones(len(df),bool),
  "dc_net>0":df.dc_net_rate.values>0,
  "dc_net<0":df.dc_net_rate.values<0,
  "dc_net>5":df.dc_net_rate.values>5,
  "dc_net<-5":df.dc_net_rate.values<-5,
  "main>0":df.main_rate.values>0,
  "main<0":df.main_rate.values<0,
  "dc_elg>0":df.dc_elg.values>0,
  "dc_elg<0":df.dc_elg.values<0,
  "dc_lg>0":df.dc_lg.values>0,
  "dc_lg<0":df.dc_lg.values<0,
  "dc_sm<0":df.dc_sm.values<0,
  "dc_sm>0":df.dc_sm.values>0,
  "hk_ratio>1":df.hk_ratio.values>1,
  "hk_ratio>3":df.hk_ratio.values>3,
  "hk_ratio<1":df.hk_ratio.values<1,
  "mg_rzrqye>...":df.mg_rzrqye.values>0,
  "dc_net>0&main>0":(df.dc_net_rate.values>0)&(df.main_rate.values>0),
  "dc_net<0&dc_sm>0":(df.dc_net_rate.values<0)&(df.dc_sm.values>0),
  "dc_net>0&dc_sm<0":(df.dc_net_rate.values>0)&(df.dc_sm.values<0),
  "main>0&dc_sm<0":(df.main_rate.values>0)&(df.dc_sm.values<0),
 }
 for n,c in conds.items(): ev(n,base&c)
 res.sort(key=lambda x:-(x["ex_win"] or 0))
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res[:20]],ensure_ascii=False,indent=2))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
