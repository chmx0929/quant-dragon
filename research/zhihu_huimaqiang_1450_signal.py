# -*- coding: utf-8 -*-
"""涨停回马枪：用 14:50 之前分钟数据做信号+入场（无收盘后信息）。"""
import pickle,numpy as np,json,pandas as pd
from pathlib import Path
R=Path(r"E:/quant-dragon"); MIN=R/"data/minute/by_stock"
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes()); ind=pickle.loads((R/"research/selection_lab/industry_map.pkl").read_bytes())
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
C={c:np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float) for c in codes}
O={c:np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float) for c in codes}
H={c:np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float) for c in codes}
L={c:np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float) for c in codes}
A={c:np.array([((m[d].get(c) or {}).get("amount") or np.nan) for d in days],float) for c in codes}
TR={c:np.array([(m[d].get(c) or {}).get("turnover_rate") or np.nan for d in days],float) for c in codes}
U={d:[x for x in (lim.get(d) or []) if x.get("limit")=="U"] for d in days}; Ucode={d:{x.get("ts_code") for x in U[d]} for d in days}
sec_cnt={d:{} for d in days}
for d in days:
 for x in U[d]:
  c=x.get('ts_code'); s=ind.get(c)
  if s: sec_cnt[d][s]=sec_cnt[d].get(s,0)+1
cost=0.0036908
def asof(c,date,hhmm='14:50'):
 p=MIN/f"{c.replace('.','_')}.parquet"
 if not p.exists(): return None
 try: df=pd.read_parquet(p,columns=['trade_time','close','low','amount'])
 except: return None
 dt=pd.to_datetime(df['trade_time']); mask=dt.dt.strftime('%Y%m%d')==date
 x=df.loc[mask]; x=x[dt.loc[mask].dt.strftime('%H:%M')<=hhmm]
 if len(x)==0: return None
 return float(x['close'].iloc[-1]),float(x['low'].min()),float(x['amount'].sum()),float(df.loc[mask,'amount'].sum())
events=[]; miss=0
for i in range(5,len(days)-12):
 d=days[i]
 for x in U[d]:
  c=x.get('ts_code')
  if c not in C: continue
  s=ind.get(c)
  if not s or sec_cnt[d].get(s,0)<3: continue
  if not (5<=TR[c][i]<=15): continue
  ft=str(x.get('first_time') or '').zfill(6)
  if ft>'103000' or int(x.get('open_times') or 0)>0: continue
  o,cl,h,l=O[c][i],C[c][i],H[c][i],L[c][i]
  if not (o>0 and cl>o and h>l): continue
  prev=set()
  for k in range(1,6): prev|=Ucode.get(days[i-k]) or set()
  if c in prev: continue
  # limit day full minute amount
  lim_asof=asof(c,d,'15:00')
  if not lim_asof: continue
  volD=lim_asof[3]; lowD=L[c][i]; upper=lowD+0.5*(cl-lowD); entry=None; entry_i=None
  for k in range(2,6):
   j=i+k
   if j>=len(days): break
   q=asof(c,days[j],'14:50')
   if not q: continue
   px,low,amt,_=q
   if not np.isfinite(amt) or amt>volD/3: continue
   if low<lowD*0.985 or px<upper: continue
   entry=px; entry_i=j; break
  if entry is None: continue
  exitp=None; reason=''
  for j in range(entry_i+1,min(len(days),entry_i+11)):
   if not np.isfinite(H[c][j]): continue
   if L[c][j] <= entry*0.95: exitp=entry*0.95; reason='stop'; break
   if H[c][j] >= entry*1.08: exitp=entry*1.08; reason='target'; break
  if exitp is None:
   j=min(len(days)-1,entry_i+10); exitp=C[c][j] if np.isfinite(C[c][j]) else None; reason='time'
  if exitp is None: continue
  events.append(dict(signal=d,c=c,sector=s,entry_date=days[entry_i],entry=entry,ret=exitp/entry*(1-cost)*100-100,reason=reason))
print('events',len(events))
if events:
 v=np.array([e['ret'] for e in events]); print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
 import collections; print(collections.Counter(e['reason'] for e in events))
 (R/'reports/zhihu_huimaqiang_1450_signal.json').write_text(json.dumps(events,ensure_ascii=False,indent=1),encoding='utf-8')
