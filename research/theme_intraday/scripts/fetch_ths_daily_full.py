# -*- coding: utf-8 -*-
"""用Tushare ths_daily补齐全部同花顺指数日线。"""
import pickle,time
from pathlib import Path
import tushare as ts
from config.settings import tushare_token
R=Path(r"E:/quant-dragon");pro=ts.pro_api(tushare_token())
TI=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes())
codes=list(dict.fromkeys(str(x["ts_code"]) for x in TI if x.get("ts_code")))
out={}
for i,c in enumerate(codes,1):
 try:
  df=pro.ths_daily(ts_code=c,start_date="20200101",end_date="20261211")
  if df is not None and len(df):
   df=df.sort_values("trade_date")
   out[c]={"dates":df["trade_date"].astype(str).tolist(),"close":df["close"].astype(float).tolist(),"name":next((x["name"] for x in TI if x["ts_code"]==c),"")}
 except Exception as e:
  print("ERR",c,type(e).__name__,flush=True)
 if i%100==0:
  print(i,"/",len(codes),"saved",len(out),flush=True)
  (R/"data/ths/ths_daily_full.pkl").write_bytes(pickle.dumps(out))
(R/"data/ths/ths_daily_full.pkl").write_bytes(pickle.dumps(out))
print("done",len(out),"of",len(codes))
