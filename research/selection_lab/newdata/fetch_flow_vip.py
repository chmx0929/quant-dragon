#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch Tushare VIP fund-flow / 龙虎榜 / 北向持股 daily data."""
from __future__ import annotations
import pickle,sys,time
from pathlib import Path
import pandas as pd
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
from datahub.rate_limit import get_pro
OUTDIR=ROOT/"research/selection_lab/newdata"; OUTDIR.mkdir(parents=True,exist_ok=True)
START="20240101"; END="20261127"
def main():
 pro=get_pro()
 cal=pro.query("trade_cal",exchange="SSE",start_date=START,end_date=END)
 days=sorted(cal[cal.is_open==1].cal_date.astype(str).tolist())
 print("days",len(days),flush=True)
 # market north flow one call
 try:
  hsgt=pro.query("moneyflow_hsgt",start_date=START,end_date=END)
  hsgt.to_pickle(OUTDIR/"moneyflow_hsgt.pkl"); print("hsgt",len(hsgt),flush=True)
 except Exception as e: print("hsgt ERR",type(e).__name__,str(e)[:160],flush=True)
 specs=[("moneyflow_dc",{}),("top_list",{}),("top_inst",{}),("hk_hold",{}),("margin_detail",{})]
 for api,extra in specs:
  out=OUTDIR/f"{api}.pkl"
  rows=[]
  if out.exists():
   try: rows=pickle.loads(out.read_bytes()); rows=rows if isinstance(rows,list) else []
   except Exception: rows=[]
  done=set()
  if rows:
   for df in rows:
    if len(df) and "trade_date" in df.columns: done.add(str(df.trade_date.iloc[0]))
  todo=[d for d in days if d not in done]
  print(api,"done",len(done),"todo",len(todo),flush=True)
  for i,d in enumerate(todo):
   try:
    df=pro.query(api,trade_date=d,**extra)
    if len(df): rows.append(df)
   except Exception as e:
    print("ERR",api,d,type(e).__name__,str(e)[:100],flush=True); time.sleep(1)
   if (i+1)%50==0:
    out.write_bytes(pickle.dumps(rows,protocol=4)); print(api,i+1,"/",len(todo),"frames",len(rows),flush=True)
  out.write_bytes(pickle.dumps(rows,protocol=4)); print("saved",api,len(rows),flush=True)
if __name__=="__main__": main()
