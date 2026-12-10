# -*- coding: utf-8 -*-
"""B站首板战法简化验证：首板涨停次日开盘买，再下一日开盘卖，等权。"""
import pickle,re,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
L=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
def run(cond,label):
 by={}
 for d,rows in L.items():
  if d not in di or d<"20261001":continue
  i=di[d]+1
  if i+1>=len(days):continue
  cs=[]
  for r in rows:
   if r.get("limit_times")!=1:continue
   if not cond(r):continue
   c=str(r.get("ts_code"))
   O=np.array([(m[x].get(c) or {}).get("open") or np.nan for x in days],float)
   if np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1]):cs.append(float((O[i+1]/O[i]-1)*100-.36908))
  if cs:by[d]=float(np.mean(cs))
 if not by:print(label,"no trades");return
 v=np.array(list(by.values()));eq=1;peak=1;mdd=0
 for x in v:eq*=1+x/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
 print(label,"days",len(v),"trades",sum(1 for d,rows in L.items() if d>=min(by) and d<=max(by) for r in rows if r.get("limit_times")==1 and cond(r)),"win",round(float((v>0).mean()*100),1),"mean",round(float(v.mean()),2),"cum",round((eq-1)*100,2),"mdd",round(mdd*100,2),"range",min(by),max(by))
run(lambda r:True,"first_board_all")
run(lambda r:(r.get("open_times") or 0)<=2,"first_board_open<=2")
run(lambda r:(r.get("open_times") or 0)==0,"first_board_open0")
run(lambda r:float(r.get("amount") or 0)>=5e8,"first_board_amt>=5e8")
