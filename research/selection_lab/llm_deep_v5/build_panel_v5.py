#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build panel_v5: panel_v4 + tech/LLM/news/CCTV daily features."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); D=ROOT/"research/selection_lab/newdata"; V4=ROOT/"research/selection_lab/llm_deep_v4/panel_v4.pkl"; OUT=ROOT/"research/selection_lab/llm_deep_v5/panel_v5.pkl"
TECH=["cyq_winner","cyq_cost_ratio","cyq_spread","macd_norm","rsi6","rsi12","kdj_j","cci","boll_pos","hsgt_net","hsgt_rank"]
def main():
 panel=pickle.loads(V4.read_bytes()); days=panel["days"]; codes=panel["codes"]; nd,ncode=len(days),len(codes)
 tech=pickle.loads((D/"tech_features.pkl").read_bytes()); tech["trade_date"]=tech.trade_date.astype(str); tech["ts_code"]=tech.ts_code.astype(str)
 tech=tech[tech.trade_date.isin(set(days)) & tech.ts_code.isin(set(codes))]
 print("tech rows",len(tech),flush=True)
 mats=[]; names=[]; miss=np.zeros((nd,ncode),np.float32)
 for f in TECH:
  pv=tech.pivot_table(index="trade_date",columns="ts_code",values=f,aggfunc="mean").reindex(index=days,columns=codes)
  miss += pv.isna().values.astype(np.float32)
  rank=pv.rank(axis=1,pct=True)
  mats.append(rank.fillna(0.5).values.astype(np.float32)); names.append(f); print(f,flush=True)
 miss=miss/len(TECH); mats.append(miss.astype(np.float32)); names.append("tech_missing")
 # daily features
 llm=json.loads((D/"llm_daily_scores.json").read_text(encoding="utf-8"))
 mn=pickle.loads((D/"major_news_daily.pkl").read_bytes()); cv=pickle.loads((D/"cctv_daily.pkl").read_bytes())
 daily_miss=np.zeros((nd,),np.float32)
 def add_day(name,fn):
  arr=np.full(nd,0.5,np.float32); hit=0
  for i,d in enumerate(days):
   v=fn(d)
   if v is None:
    daily_miss[i]+=1; continue
   arr[i]=v; hit+=1
  mats.append(np.repeat(arr[:,None],ncode,axis=1)); names.append(name)
  print(name,"hit",hit,flush=True)
 add_day("llm_day",lambda d: ((float(llm[str(d)]) + 2.0)/4.0) if str(d) in llm else None)
 def mval(d,k):
  x=mn.get(str(d)); return None if x is None else x.get(k)
 add_day("major_policy",lambda d: (lambda v: None if v is None else float(v)/(float(v)+20.0))(mval(d,"policy")))
 add_day("major_pos",lambda d: (lambda v: None if v is None else float(v)/(float(v)+50.0))(mval(d,"pos")))
 add_day("major_strong",lambda d: (lambda v: None if v is None else float(v)/(float(v)+5.0))(mval(d,"strong")))
 add_day("cctv_policy",lambda d: (lambda v: None if v is None else float(v)/(float(v)+5.0))((cv.get(str(d)) or {}).get("policy") if str(d) in cv else None))
 mats.append(np.repeat((daily_miss/5.0)[:,None],ncode,axis=1).astype(np.float32)); names.append("daily_missing")
 FLOW=np.stack(mats,axis=2).astype(np.float32)
 print("v5 add",FLOW.shape,names,flush=True)
 p5=dict(panel); p5["STAT"]=np.concatenate([panel["STAT"].astype(np.float32),FLOW],axis=2); p5["STAT_names"]=list(panel["STAT_names"])+names; p5["v5_names"]=names
 OUT.parent.mkdir(parents=True,exist_ok=True); OUT.write_bytes(pickle.dumps(p5,protocol=4)); print("saved",OUT,p5["STAT"].shape,flush=True)
if __name__=="__main__": main()
