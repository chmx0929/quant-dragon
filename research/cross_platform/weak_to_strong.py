# -*- coding: utf-8 -*-
"""弱转强：昨日触板未封(炸板)，今日高开1~5%，开盘买；统计当日封板率/收益。"""
import pickle,numpy as np,json
from pathlib import Path
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
O={};H={};L={};C={};P={}
for c in codes:
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 P[c]=np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float)
cost=0.0036908
def stats(rows,label):
 if not rows: print(label,'n0');return
 v=np.array([x['ret_close'] for x in rows]);v2=np.array([x['ret_t1'] for x in rows]);hit=np.mean([x['hit'] for x in rows])*100
 print(label,'n',len(rows),'hit%',round(hit,2),'close mean',round(float(v.mean()),2),'win',round(float((v>0).mean()*100),1),'t1 mean',round(float(v2.mean()),2),'t1 win',round(float((v2>0).mean()*100),1))
for lo,hi in [(0,5),(1,5),(1,4),(2,5)]:
 rows=[]
 for i in range(3,len(days)-2):
  for c in codes:
   if not (np.isfinite(P[c][i-1]) and np.isfinite(H[c][i-1]) and np.isfinite(C[c][i-1]) and np.isfinite(O[c][i]) and np.isfinite(C[c][i])): continue
   prev_close=C[c][i-1]
   if prev_close<=0: continue
   high_pct=(H[c][i-1]/prev_close-1)*100
   if not (high_pct>=9.5 and P[c][i-1]<9.5): continue
   gap=(O[c][i]/prev_close-1)*100
   if not (lo<=gap<=hi): continue
   entry=O[c][i]
   if entry<=0: continue
   ret_close=C[c][i]/entry*(1-cost)-1
   t1=C[c][i+1] if np.isfinite(C[c][i+1]) else entry
   ret_t1=t1/entry*(1-cost)-1
   hit=bool(np.isfinite(P[c][i]) and P[c][i]>=9.5)
   rows.append(dict(d=days[i],c=c,gap=gap,ret_close=ret_close*100,ret_t1=ret_t1*100,hit=hit))
 stats(rows,f'gap{lo}-{hi}')
