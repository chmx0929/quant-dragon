# -*- coding: utf-8 -*-
"""回马枪变体A：去掉涨停日额外条件（首封/开板/换手/板块），保留首板+回调参照；回调日收盘确认，次日开盘买。"""
import pickle,numpy as np,json
from pathlib import Path
R=Path(r"E:/quant-dragon"); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
C={};O={};H={};L={};A={}
for c in codes:
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
 A[c]=np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float)
U={d:{x.get('ts_code') for x in (lim.get(d) or []) if x.get('limit')=='U'} for d in days}
cost=0.0036908; ev=[]
for i in range(5,len(days)-13):
 d=days[i]
 for c in U[d]:
  if c not in C: continue
  prev=set()
  for k in range(1,6): prev |= U.get(days[i-k]) or set()
  if c in prev: continue
  if not np.isfinite(C[c][i]) or C[c][i]<=0: continue
  volD=A[c][i]; lowD=L[c][i]; upper=lowD+0.5*(C[c][i]-lowD)
  if not np.isfinite(volD) or volD<=0: continue
  entry=None; entry_i=None
  for k in range(2,6):
   j=i+k
   if j>=len(days): break
   if not np.isfinite(A[c][j]) or A[c][j]>volD/3: continue
   if not np.isfinite(L[c][j]) or L[c][j]<lowD*0.985: continue
   if not np.isfinite(C[c][j]) or C[c][j]<upper: continue
   if j+1>=len(days): break
   if not np.isfinite(O[c][j+1]) or O[c][j+1]<=0: break
   entry=O[c][j+1]; entry_i=j+1; break
  if entry is None: continue
  exitp=None
  for j in range(entry_i,min(len(days),entry_i+11)):
   if not np.isfinite(H[c][j]): continue
   if L[c][j]<=entry*0.95: exitp=entry*0.95; break
   if H[c][j]>=entry*1.08: exitp=entry*1.08; break
  if exitp is None:
   j=min(len(days)-1,entry_i+10); exitp=C[c][j] if np.isfinite(C[c][j]) else None
  if exitp is None: continue
  ev.append(exitp/entry*(1-cost)*100-100)
print('events',len(ev))
if ev:
 v=np.array(ev); print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
(R/"reports/huimaqiang_variantA.json").write_text(json.dumps(ev),encoding='utf-8')
