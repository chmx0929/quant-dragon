# -*- coding: utf-8 -*-
"""UP 95391373 可量化规则的初筛：首板缩量次日 / 倍量阳，持有 3/5/10 日。"""
import pickle,json,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon")
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
master=pickle.loads((R/"data/alt/v7_security_master.pkl").read_bytes()) if (R/"data/alt/v7_security_master.pkl").exists() else {}
# 可交易股票池：主板、非ST/退、上市>=60、排除688/300/8/4/920
codes=set()
for d,rec in m.items():
 for c in rec: codes.add(c)
def ok(c):
 if c.startswith(("688","689","300","301","302","8","4","920")): return False
 n=(master.get(c) or [None])[0] if master else None
 if isinstance(n,tuple): n=n[0]
 if n and ("ST" in str(n) or "退" in str(n)): return False
 return True
codes=[c for c in codes if ok(c)]
print("codes",len(codes))
C={c:np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float) for c in codes}
O={c:np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float) for c in codes}
V={c:np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float) for c in codes}
A={c:np.array([((m[d].get(c) or {}).get("amount") or np.nan)*1000 for d in days],float) for c in codes}
P={c:np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float) for c in codes}
H={c:np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float) for c in codes}
L={c:np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float) for c in codes}
limU={d:{x.get("ts_code") for x in (lim.get(d) or []) if x.get("limit")=="U"} for d in days}
cost=0.0036908
def fwd(c,e,n):
 j=e+n
 if j>=len(days): return None
 o=O[c][j]
 if not np.isfinite(o) or o<=0: return None
 return o/O[c][e]*(1-cost)-1
def add(events,c,d,e): 
 for n in (3,5,10):
  r=fwd(c,e,n)
  if r is not None: events.setdefault(n,[]).append(r*100)
def stats(v):
 v=np.array(v,float); return {"n":int(len(v)),"mean":round(float(v.mean()),3),"median":round(float(np.median(v)),3),"win":round(float((v>0).mean()*100),1)}
# 数据集 2022-01 ~ 2026-12
start=di.get("20220104",0); end=len(days)-11
sig1={}; sig1_ctl={}; sig2={}
for i in range(start,end):
 d=days[i]; U=limU.get(d) or set()
 for c in codes:
  Cc=C[c]; Oc=O[c]; Vc=V[c]; Pc=P[c]; Ac=A[c]
  if not np.isfinite(Cc[i]) or not np.isfinite(Vc[i]) or Vc[i]<=0: continue
  # 倍量阳
  if i>0 and np.isfinite(Vc[i-1]) and Vc[i-1]>0 and Vc[i]>=2*Vc[i-1] and Pc[i]>=5 and Cc[i]>Oc[i]:
   if np.isfinite(Oc[i+1]) and Oc[i+1]>0 and Oc[i+1]/Cc[i]-1<0.095:
    add(sig2,c,i,i+1)
  if c in U:
   # 首板：前5日无涨停
   prev=set()
   for k in range(1,6):
    prev |= limU.get(days[i-k]) or set()
   if c in prev: continue
   # 当日放量 >=1.5倍前5日均量
   v5=np.nanmean(Vc[i-5:i]) if i>=5 else np.nan
   if not np.isfinite(v5) or Vc[i]<1.5*v5: continue
   # 次日缩量 <=2/3、非涨停、涨跌幅在[-5,5]
   if i+1>=len(days): continue
   if not np.isfinite(Vc[i+1]) or Vc[i+1]>2/3*Vc[i]: continue
   if c in (limU.get(days[i+1]) or set()): continue
   if not (-5<=Pc[i+1]<=5): continue
   # 入场 D+2 开盘
   if i+2>=len(days) or not np.isfinite(Oc[i+2]) or Oc[i+2]<=0: continue
   if Oc[i+2]/Cc[i+1]-1>=0.095: continue
   add(sig1,c,i,i+2)
   # control: 次日不缩量
   if Vc[i+1]>Vc[i] and np.isfinite(Oc[i+2]) and Oc[i+2]>0 and Oc[i+2]/Cc[i+1]-1<0.095:
    add(sig1_ctl,c,i,i+2)
print("首板缩量次日",{k:stats(v) for k,v in sig1.items()})
print("首板不缩量对照",{k:stats(v) for k,v in sig1_ctl.items()})
print("倍量阳",{k:stats(v) for k,v in sig2.items()})
# 基线：每20个交易日抽样全池，下一开盘买入，持有3/5/10
base={}
for i in range(start,end,20):
 if i+11>=len(days): break
 for c in codes:
  if not np.isfinite(O[c][i+1]) or O[c][i+1]<=0: continue
  add(base,c,i,i+1)
print("基线",{k:stats(v) for k,v in base.items()})
(R/"reports/up95391373_candidate_screen.json").write_text(json.dumps({"sig1":{k:stats(v) for k,v in sig1.items()},"sig1_ctl":{k:stats(v) for k,v in sig1_ctl.items()},"sig2":{k:stats(v) for k,v in sig2.items()},"base":{k:stats(v) for k,v in base.items()}},ensure_ascii=False,indent=1),encoding="utf-8")
