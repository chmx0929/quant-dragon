# -*- coding: utf-8 -*-
"""微博博主推荐：等权日组合复利（T+1开盘买，次日开盘卖）。"""
import json,pickle,numpy as np
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";rows=json.loads((A/"weibo_kol/analysis2.json").read_text(encoding="utf-8"))["rows"]
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
def next_i(date):
 if date in di:return di[date]+1
 for i,d in enumerate(days):
  if d>date:return i
 return None
# create rec returns
recs=[]
for r in rows:
 if not ("20261001"<=r["date"]<="20261210"):continue
 i=next_i(r["date"])
 if i is None or i+1>=len(days):continue
 c=r["full"];O=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 if not(np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1])):continue
 recs.append({**r,"entry_date":days[i],"ret":float((O[i+1]/O[i]-1)*100-0.36908)})
print("eval recs",len(recs),flush=True)
def portfolio(fn,label):
 by=defaultdict(dict)  # entry_date -> code -> list
 for r in recs:
  if fn(r):by[r["entry_date"]].setdefault(r["code"],[]).append(r)
 drs=[];dates=[]
 for d in days:
  if d not in by:continue
  vals=[];cons=[]
  for c,rs in by[d].items():
   vals.append(np.mean([x["ret"] for x in rs]))
  if not vals:continue
  drs.append(float(np.mean(vals)));dates.append(d)
 v=np.array(drs);eq=1.0;peak=1.0;mdd=0
 for x in drs:
  eq*=1+x/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
 print(label,"days",len(v),"recs",sum(len([r for r in recs if fn(r) and r['entry_date']==d]) for d in dates),"daily mean",round(float(v.mean()),3),"cum",round((eq-1)*100,2),"mdd",round(mdd*100,2),"daily win",round(float((v>0).mean()*100),1),"sharpe",round(float(v.mean()/v.std()*np.sqrt(242)),2) if v.std()>0 else None,"range",dates[0],dates[-1])
 return eq,mdd,dates,drs
portfolio(lambda r:True,"ALL")
portfolio(lambda r:r["personal"],"PERSONAL")
portfolio(lambda r:not r["personal"],"MEDIA")
portfolio(lambda r:r["personal"] and r["blogger"] in ("价值投资日志","连板精英","股市-黑马首席分析导师","A股菲菲"),"TOP_PERSONAL")
# consensus >=2 personal
def cons_sel(r):
 # not possible from rec alone; mark after grouping later; use portfolio custom
 return False
# custom consensus
by=defaultdict(dict)
for r in recs:
 if r["personal"]:by[r["entry_date"]].setdefault(r["code"],[]).append(r)
drs=[]
for d in days:
 if d not in by:continue
 vals=[]
 for c,rs in by[d].items():
  if len({x["uid"] for x in rs})>=2:vals.append(np.mean([x["ret"] for x in rs]))
 if vals:drs.append(float(np.mean(vals)))
v=np.array(drs);eq=1;peak=1;mdd=0
for x in drs:eq*=1+x/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
print("PERSONAL_CONS>=2","days",len(v),"cum",round((eq-1)*100,2),"mdd",round(mdd*100,2),"daily mean",round(float(v.mean()),3) if len(v) else None)
