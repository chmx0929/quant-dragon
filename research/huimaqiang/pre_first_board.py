# -*- coding: utf-8 -*-
"""预首板：前日收盘满足“大阳后缩量回调”条件，次日开盘买，统计当天首板命中率。"""
import pickle,numpy as np,json
from pathlib import Path
R=Path(r"E:/quant-dragon"); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
C={};O={};H={};L={};A={};P={}
for c in codes:
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
 A[c]=np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float)
 P[c]=np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float)
U={d:{x.get('ts_code') for x in (lim.get(d) or []) if x.get('limit')=='U'} for d in days}
cost=0.0036908; rows=[]; hits=0
for i in range(8,len(days)-2):
 d=days[i]
 for c in codes:
  # 参考大阳 R at i-k? search reference days R in [i-5,i-2]
  for k in range(2,6):
   r=i-k
   if r<5: continue
   if not (np.isfinite(P[c][r]) and P[c][r]>=7 and C[c][r]>O[c][r] and H[c][r]>L[c][r]): continue
   if c in U.get(days[r],set()): continue
   # no limit-up from R..T (so next day can be first board)
   if any(c in U.get(days[j],set()) for j in range(r,i+1)): continue
   volR=A[c][r]; lowR=L[c][r]
   if not (np.isfinite(volR) and volR>0): continue
   # pullback conditions at T
   ok=True
   for j in range(r+1,i+1):
    if not np.isfinite(L[c][j]) or L[c][j]<lowR*0.985: ok=False; break
    if j==i:
     if not np.isfinite(A[c][i]) or A[c][i]>volR/3: ok=False
     if not np.isfinite(C[c][i]) or C[c][i]<lowR+0.5*(C[c][r]-lowR): ok=False
   if not ok: continue
   # T+1 open buy, same-day close sell; hit if T+1 U
   if not np.isfinite(O[c][i+1]) or O[c][i+1]<=0: continue
   entry=O[c][i+1]; exitp=C[c][i+1]
   if not np.isfinite(exitp): continue
   # gap abort >=9.5%
   if O[c][i+1]/C[c][i]-1>=0.095: continue
   isU=c in U.get(days[i+1],set())
   ret=exitp/entry*(1-cost)-1
   rows.append(dict(date=d,c=c,ref_date=days[r],k=k,entry=entry,ret=ret*100,hit=isU))
   if isU: hits+=1
   break
print('events',len(rows),'hits',hits,'hit_rate',round(hits/max(1,len(rows))*100,2))
if rows:
 v=np.array([x['ret'] for x in rows]); print('mean',round(float(v.mean()),3),'median',round(float(np.median(v)),3),'win',round(float((v>0).mean()*100),1))
 import collections; print('by_k',collections.Counter(x['k'] for x in rows))
 (R/'reports/pre_first_board.json').write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding='utf-8')
