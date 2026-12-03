#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build llm_deep_v4 panel: append Tushare VIP flow static features to STAT."""
from __future__ import annotations
import pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); SRC=ROOT/"research/selection_lab/llm_deep/panel.pkl"; FL=ROOT/"research/selection_lab/newdata/flow_features.pkl"; OUT=ROOT/"research/selection_lab/llm_deep_v4/panel_v4.pkl"
FEATS=["dc_net_rate","main_rate","dc_elg","dc_lg","dc_sm","top_net_rate","inst_net","hk_ratio","mg_rzrqye"]
def main():
 panel=pickle.loads(SRC.read_bytes()); fl=pickle.loads(FL.read_bytes())
 days=panel["days"]; codes=panel["codes"]; nd,ncode=len(days),len(codes)
 fl=fl.copy(); fl["trade_date"]=fl.trade_date.astype(str); fl["ts_code"]=fl.ts_code.astype(str)
 # keep only dates/codes in panel
 fl=fl[fl.trade_date.isin(set(days)) & fl.ts_code.isin(set(codes))]
 print("flow rows retained",len(fl),flush=True)
 mats=[]; names=[]
 for f in FEATS:
  if f not in fl.columns: continue
  pv=fl.pivot_table(index="trade_date",columns="ts_code",values=f,aggfunc="mean")
  pv=pv.reindex(index=days,columns=codes)
  # cross-sectional median fill; then rank pct; missing -> 0 centered
  med=pv.median(axis=1)
  filled=pv.apply(lambda row: row.fillna(med.get(row.name,np.nan)),axis=1)
  # fallback 0
  filled=filled.fillna(0.0)
  rank=filled.rank(axis=1,pct=True)
  centered=rank.fillna(0.5).values.astype(np.float32)
  mats.append(centered); names.append(f)
  print(f,len(centered),np.isfinite(centered).mean(),flush=True)
 # top_flag binary (missing 0), missing indicators
 if "top_flag" in fl.columns:
  pv=fl.pivot_table(index="trade_date",columns="ts_code",values="top_flag",aggfunc="max").reindex(index=days,columns=codes)
  top=pv.fillna(0).values.astype(np.float32); mats.append(top); names.append("top_flag")
 # missing count for key features
 key=["dc_net_rate","hk_ratio","main_rate"]
 miss=np.zeros((nd,ncode),np.float32)
 for f in key:
  pv=fl.pivot_table(index="trade_date",columns="ts_code",values=f,aggfunc="mean").reindex(index=days,columns=codes)
  miss += pv.isna().values.astype(np.float32)
 miss=miss/len(key)
 mats.append(miss.astype(np.float32)); names.append("flow_missing")
 FLOW=np.stack(mats,axis=2).astype(np.float32)
 print("FLOW",FLOW.shape,names,flush=True)
 p4=dict(panel)
 p4["STAT"]=np.concatenate([panel["STAT"].astype(np.float32),FLOW],axis=2)
 p4["STAT_names"]=list(panel["STAT_names"])+names
 p4["flow_names"]=names
 p4["flow_source"]="research/selection_lab/newdata/flow_features.pkl"
 OUT.parent.mkdir(parents=True,exist_ok=True); OUT.write_bytes(pickle.dumps(p4,protocol=4))
 print("saved",OUT,"STAT",p4["STAT"].shape,flush=True)
if __name__=="__main__": main()
