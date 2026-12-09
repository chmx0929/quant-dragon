# -*- coding: utf-8 -*-
"""知乎「涨停回马枪」初筛：首板→缩量回调→尾盘买→-5%/ +8~15%。"""
import pickle,numpy as np,json
from pathlib import Path
R=Path(r"E:/quant-dragon"); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes()); ind=pickle.loads((R/"research/selection_lab/industry_map.pkl").read_bytes())
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
C={c:np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float) for c in codes}
O={c:np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float) for c in codes}
H={c:np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float) for c in codes}
L={c:np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float) for c in codes}
A={c:np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float) for c in codes}
TR={c:np.array([(m[d].get(c) or {}).get("turnover_rate") or np.nan for d in days],float) for c in codes}
U={d:[x for x in (lim.get(d) or []) if x.get("limit")=="U"] for d in days}
Ucode={d:{x.get("ts_code") for x in U[d]} for d in days}
sec_cnt={}
for d in days:
 cnt={}
 for x in U[d]:
  c=x.get("ts_code"); s=ind.get(c)
  if s: cnt[s]=cnt.get(s,0)+1
 sec_cnt[d]=cnt
cost=0.0036908
def ret(entry,exit_): return exit_/entry*(1-cost)-1
events=[]; sigdays=set()
for i in range(5,len(days)-12):
 d=days[i]
 for x in U[d]:
  c=x.get("ts_code")
  if c not in C: continue
  s=ind.get(c)
  if not s or sec_cnt[d].get(s,0)<3: continue
  if not (5<=TR[c][i]<=15): continue
  ft=str(x.get("first_time") or "").zfill(6)
  if ft>"103000": continue
  if int(x.get("open_times") or 0)>0: continue
  o,cl,h,l=C[c][i]*0+O[c][i],C[c][i],H[c][i],L[c][i]
  if not (o>0 and cl>o and h>l): continue
  # 前5日无涨停
  prev=set()
  for k in range(1,6): prev|=Ucode.get(days[i-k]) or set()
  if c in prev: continue
  volD=A[c][i]; lowD=L[c][i]; upper=lowD+0.5*(cl-lowD)
  entry=None; kk=None
  for k in range(1,6):
   j=i+k
   if j>=len(days): break
   if not np.isfinite(A[c][j]) or A[c][j]>volD/3: continue
   if not np.isfinite(L[c][j]) or L[c][j]<lowD*0.985: continue
   if not np.isfinite(C[c][j]) or C[c][j]<upper: continue
   if k<2: continue
   entry=O[c][j+1] if j+1<len(days) and np.isfinite(O[c][j+1]) and O[c][j+1]>0 else None; kk=k; entry_i=j+1; break
  if entry is None: continue
  # 出场：-5% stop / +8% target / 10日
  exitp=None; reason=""
  for j in range(entry_i,min(len(days),entry_i+11)):
   if not np.isfinite(H[c][j]): continue
   if L[c][j] <= entry*0.95: exitp=entry*0.95; reason="stop"; break
   if H[c][j] >= entry*1.08: exitp=entry*1.08; reason="target"; break
  if exitp is None:
   j=min(len(days)-1,entry_i+10); exitp=C[c][j] if np.isfinite(C[c][j]) else None; reason="time"
  if exitp is None: continue
  events.append(dict(date=d,signal=d,c=c,sector=s,entry_date=days[entry_i],entry=entry,ret=ret(entry,exitp)*100,reason=reason,hold=entry_i-i))
print('events',len(events))
if events:
 v=np.array([e['ret'] for e in events]); print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
 from collections import Counter
 print('reasons',Counter(e['reason'] for e in events)); print('hold',Counter(e['hold'] for e in events))
 (R/"reports/zhihu_huimaqiang_nextopen.json").write_text(json.dumps(events,ensure_ascii=False,indent=1),encoding='utf-8')
