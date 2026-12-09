# -*- coding: utf-8 -*-
"""涨停回马枪：14:50 分钟价入场复核。"""
import json,pickle,numpy as np,pandas as pd
from pathlib import Path
R=Path(r"E:/quant-dragon"); MIN=R/"data/minute/by_stock"; ev=json.loads((R/"reports/zhihu_huimaqiang.json").read_text(encoding="utf-8"))
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
C={};H={};L={};O={}
for e in ev:
 c=e['c']
 if c not in C:
  C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
  H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
  L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
  O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
cost=0.0036908; out=[]; miss=0
for e in ev:
 c=e['c']; ed=e['entry_date']; 
 p=MIN/f"{c.replace('.','_')}.parquet"
 if not p.exists(): miss+=1; continue
 df=pd.read_parquet(p,columns=['trade_time','close'])
 dt=pd.to_datetime(df['trade_time']); mask=(dt.dt.strftime('%Y%m%d')==ed)&(dt.dt.strftime('%H:%M')=='14:50')
 sub=df.loc[mask,'close']
 if len(sub)==0:
  # last <=14:50
  mask=(dt.dt.strftime('%Y%m%d')==ed)&(dt.dt.strftime('%H:%M')<='14:50')
  sub=df.loc[mask,'close'].tail(1)
 if len(sub)==0: miss+=1; continue
 entry=float(sub.iloc[-1]); i=di[ed]
 exitp=None; reason=''
 for j in range(i+1,min(len(days),i+11)):
  if not np.isfinite(H[c][j]): continue
  if L[c][j] <= entry*0.95: exitp=entry*0.95; reason='stop'; break
  if H[c][j] >= entry*1.08: exitp=entry*1.08; reason='target'; break
 if exitp is None:
  j=min(len(days)-1,i+10); exitp=C[c][j] if np.isfinite(C[c][j]) else None; reason='time'
 if exitp is None: miss+=1; continue
 out.append(exitp/entry*(1-cost)-1)
print('events',len(ev),'used',len(out),'miss',miss)
v=np.array(out)*100; print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
