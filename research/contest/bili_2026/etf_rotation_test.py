# -*- coding: utf-8 -*-
"""行业ETF轮动/60日线下策略快速验证（与P01同区间）。"""
import pickle,json,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";E=pickle.loads((R/"data/etf/industry_etf.pkl").read_bytes());names=list(E);L=min(len(E[n]["close"]) for n in names);dates=E[names[0]]["dates"][-L:];opens=np.array([E[n]["open"][-L:] for n in names],float);closes=np.array([E[n]["close"][-L:] for n in names],float)
ma60=np.full_like(closes,np.nan)
for i in range(59,L):ma60[:,i]=closes[:,i-59:i+1].mean(axis=1)
# rotation top3 by 20d return, above MA60, weekly
equity=[];cash=1.0;pos={};last_reb=-999
def cost(x):return .0036908
for i in range(60,L-1):
 # mark
 val=cash+sum((opens[j,i]-pos[j]["px"])*0+pos[j]["shares"]*closes[j,i] for j in pos)
 # rebalance every 5 days at close i, execute open i+1 (approx use close i for simplicity? use open i+1 then mark)
 if i-last_reb>=5:
  ret20=(closes[:,i]/closes[:,i-20]-1)
  cand=[j for j in range(len(names)) if np.isfinite(ma60[j,i]) and closes[j,i]>ma60[j,i] and np.isfinite(ret20[j]) and ret20[j]>0]
  cand.sort(key=lambda j:-ret20[j]);sel=cand[:3]
  # sell existing not selected at close i (cost)
  for j in list(pos):
   if j not in sel:
    cash+=pos[j]["shares"]*closes[j,i]*(1-cost(0));del pos[j]
  # buy selected at close i (simplify; cost), allocate equal cash/len
  if sel:
   alloc=cash/len(sel)
   for j in sel:
    if j not in pos:
     px=closes[j,i];pos[j]={"shares":alloc/px,"px":px};cash-=alloc
  last_reb=i
 equity.append((dates[i],cash+sum(pos[j]["shares"]*closes[j,i] for j in pos)))
eq=np.array([x[1] for x in equity]);peak=np.maximum.accumulate(eq);mdd=float((eq/peak-1).min());cum=float(eq[-1]-1)
print("days",len(eq),"cum",round(cum*100,2),"mdd",round(mdd*100,2),"start",dates[60],"end",dates[L-2])
