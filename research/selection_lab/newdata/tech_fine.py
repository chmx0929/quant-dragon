#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fine tech/chip conditions on n80 candidate."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/tech_fine.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 fl=pickle.loads((ROOT/"research/selection_lab/newdata/flow_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 te=pickle.loads((ROOT/"research/selection_lab/newdata/tech_features.pkl").read_bytes()).rename(columns={"trade_date":"day","ts_code":"code"})
 df=df.merge(fl,on=["day","code"],how="left").merge(te,on=["day","code"],how="left"); RR._ensure(df)
 for top in (True,False):
  base=RR.gate_mask_any(df,"gate_baseline") & RR.filter_mask_any(df,"f_no_zombie") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
  if top: base &= (np.nan_to_num(df.top_flag.values,nan=0)==0)
  res=[]
  def ev(name,m):
   if m.sum()<80: return
   try: r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,name)
   except Exception: return
   if r and r["n"]>=80: res.append(r)
  conds={
   "none":np.ones(len(df),bool),
   "cyq_winner<20":df.cyq_winner.values<20,
   "cyq_winner<40":df.cyq_winner.values<40,
   "cyq_winner>60":df.cyq_winner.values>60,
   "cyq_winner>80":df.cyq_winner.values>80,
   "cost_ratio>1":df.cyq_cost_ratio.values>1,
   "cost_ratio<1":df.cyq_cost_ratio.values<1,
   "spread<0.4":df.cyq_spread.values<0.4,
   "spread>0.6":df.cyq_spread.values>0.6,
   "macd>0":df.macd_norm.values>0,
   "macd<0":df.macd_norm.values<0,
   "rsi6<70":df.rsi6.values<70,
   "rsi6>50":df.rsi6.values>50,
   "rsi12<60":df.rsi12.values<60,
   "boll_pos<0.8":df.boll_pos.values<0.8,
   "boll_pos>0.5":df.boll_pos.values>0.5,
   "cci>0":df.cci.values>0,
   "cci<0":df.cci.values<0,
   "hsgt_net>0":df.hsgt_net.values>0,
   "hsgt_rank<=10":df.hsgt_rank.values<=10,
  }
  for n,c in conds.items(): ev(n,base&c)
  res.sort(key=lambda x:-(x["ex_win"] or 0))
  print("### top",top,flush=True); print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in res[:10]],ensure_ascii=False,indent=2))
  OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__": main()
