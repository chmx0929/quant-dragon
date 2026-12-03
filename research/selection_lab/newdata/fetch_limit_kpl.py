#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch limit_list_d / kpl_list daily."""
from __future__ import annotations
import pickle,sys,time
from pathlib import Path
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT)); from datahub.rate_limit import get_pro
D=ROOT/"research/selection_lab/newdata"; START="20240101"; END="20261127"
def main():
 pro=get_pro(); cal=pro.query("trade_cal",exchange="SSE",start_date=START,end_date=END)
 days=sorted(cal[cal.is_open==1].cal_date.astype(str).tolist())
 for api in ["limit_list_d","kpl_list"]:
  out=D/f"{api}.pkl"; rows=[]
  if out.exists():
   try: rows=pickle.loads(out.read_bytes())
   except Exception: rows=[]
  done={str(df.trade_date.iloc[0]) for df in rows if len(df) and "trade_date" in df.columns}
  todo=[d for d in days if d not in done]; print(api,"todo",len(todo),flush=True)
  for i,d in enumerate(todo):
   try:
    df=pro.query(api,trade_date=d)
    if len(df): rows.append(df)
   except Exception as e: print("ERR",api,d,type(e).__name__,str(e)[:80],flush=True); time.sleep(1)
   if (i+1)%50==0: out.write_bytes(pickle.dumps(rows,protocol=4)); print(api,i+1,"/",len(todo),flush=True)
  out.write_bytes(pickle.dumps(rows,protocol=4)); print("saved",api,len(rows),flush=True)
if __name__=="__main__": main()
