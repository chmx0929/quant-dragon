#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch additional Tushare VIP stock-level flow/factor/chip data."""
from __future__ import annotations
import pickle,sys,time
from pathlib import Path
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
from datahub.rate_limit import get_pro
D=ROOT/"research/selection_lab/newdata"; START="20240101"; END="20261127"
def run(pro,api,params,out):
 rows=[]
 if out.exists():
  try: rows=pickle.loads(out.read_bytes())
  except Exception: rows=[]
 print(api,"have",len(rows),flush=True)
 try:
  cal=pro.query("trade_cal",exchange="SSE",start_date=START,end_date=END)
  days=sorted(cal[cal.is_open==1].cal_date.astype(str).tolist())
 except Exception as e: print("cal err",e); return
 done={str(df.trade_date.iloc[0]) for df in rows if len(df) and "trade_date" in df.columns}
 todo=[d for d in days if d not in done]
 for i,d in enumerate(todo):
  try:
   df=pro.query(api,trade_date=d,**params)
   if len(df): rows.append(df)
  except Exception as e:
   print("ERR",api,d,type(e).__name__,str(e)[:90],flush=True); time.sleep(1)
  if (i+1)%50==0: out.write_bytes(pickle.dumps(rows,protocol=4)); print(api,i+1,"/",len(todo),"days",len(rows),flush=True)
 out.write_bytes(pickle.dumps(rows,protocol=4)); print("saved",api,len(rows),flush=True)
def main():
 pro=get_pro()
 # market margin one range
 try:
  df=pro.query("margin",start_date=START,end_date=END); df.to_pickle(D/"margin_market.pkl"); print("margin",len(df),flush=True)
 except Exception as e: print("margin ERR",e,flush=True)
 for api,params in [("moneyflow",{}),("stk_factor",{}),("cyq_perf",{}),("hsgt_top10",{"market_type":"1"})]:
  run(pro,api,params,D/f"{api}.pkl")
if __name__=="__main__": main()
