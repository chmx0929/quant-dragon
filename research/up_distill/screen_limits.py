# -*- coding: utf-8 -*-
import pickle,numpy as np,json
from pathlib import Path
R=Path(r"E:/quant-dragon"); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}; lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
codes=[c for d in m for c in m[d]]
codes=sorted({c for c in codes if not c.startswith(("688","689","300","301","302","8","4","920"))})
C={c:np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float) for c in codes}
O={c:np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float) for c in codes}
A={c:np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float) for c in codes}
P={c:np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float) for c in codes}
L={c:np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float) for c in codes}
limU={d:{x.get("ts_code") for x in (lim.get(d) or []) if x.get("limit")=="U"} for d in days}
cost=0.0036908
def fwd(c,e,n):
 j=e+n
 if j>=len(days): return None
 o=O[c][j]
 if not np.isfinite(o) or o<=0: return None
 return o/O[c][e]*(1-cost)-1
def stats(v):
 v=np.array([x for x in v if x is not None],float)
 return {"n":len(v),"mean":round(float(v.mean()),3) if len(v) else None,"median":round(float(np.median(v)),3) if len(v) else None,"win":round(float((v>0).mean()*100),1) if len(v) else None}
# 首板次日开盘（一进二）
s1={3:[],5:[],10:[]}
for i in range(5,len(days)-11):
 d=days[i]
 for c in limU.get(d) or set():
  if c not in C: continue
  prev=set()
  for k in range(1,6): prev|=limU.get(days[i-k]) or set()
  if c in prev: continue
  if not np.isfinite(O[c][i+1]) or O[c][i+1]<=0: continue
  if O[c][i+1]/C[c][i]-1>=0.095: continue
  for n in s1: s1[n].append(fwd(c,i+1,n))
print("首板一进二",{k:stats(v) for k,v in s1.items()})
# 倍量不穿：D倍量阳，D+1..D+3最低不破D low，D+4开盘买
s2={3:[],5:[],10:[]}
for i in range(5,len(days)-16):
 for c in codes:
  if not (np.isfinite(A[c][i]) and np.isfinite(A[c][i-1]) and A[c][i]>=2*A[c][i-1] and P[c][i]>=5 and C[c][i]>O[c][i]): continue
  low=L[c][i]
  if not np.isfinite(low): continue
  ok=True
  for k in range(1,4):
   if not np.isfinite(L[c][i+k]) or L[c][i+k]<low: ok=False; break
  if not ok: continue
  if not np.isfinite(O[c][i+4]) or O[c][i+4]<=0: continue
  if O[c][i+4]/C[c][i+3]-1>=0.095: continue
  for n in s2: s2[n].append(fwd(c,i+4,n))
print("倍量不穿",{k:stats(v) for k,v in s2.items()})
# 首板缩量次日 5日持有已算；快速验证 3/10 已够
