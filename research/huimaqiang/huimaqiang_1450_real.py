# -*- coding: utf-8 -*-
"""从已筛事件复核 14:50 可执行条件（分钟数据缓存）。"""
import json,pickle,numpy as np,pandas as pd
from pathlib import Path
R=Path(r"E:/quant-dragon"); MIN=R/"data/minute/by_stock"
ev=json.loads((R/"reports/zhihu_huimaqiang.json").read_text(encoding="utf-8"))
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
C={};H={};L={};O={}
def load(c):
 if c in C: return
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
cost=0.0036908; out=[]; reject=0; miss=0
for e in ev:
 c=e['c']; sd=e['signal']; ed=e['entry_date']; load(c)
 p=MIN/f"{c.replace('.','_')}.parquet"
 if not p.exists(): miss+=1; continue
 try: df=pd.read_parquet(p,columns=['trade_time','close','low','amount'])
 except: miss+=1; continue
 dt=pd.to_datetime(df['trade_time']); ss=dt.dt.strftime('%Y%m%d'); hh=dt.dt.strftime('%H:%M')
 # limit day full amount and pullback 14:50 conditions
 lim=df.loc[ss==sd]; full=float(lim['amount'].sum()) if len(lim) else 0
 pb=df.loc[(ss==ed)&(hh<='14:50')]
 if len(pb)==0 or full<=0: miss+=1; continue
 amt=float(pb['amount'].sum()); low=float(pb['low'].min()); px=float(pb['close'].iloc[-1])
 i=di[sd]; lowD=L[c][i]; upper=lowD+0.5*(C[c][i]-lowD)
 if amt>full/3 or low<lowD*0.985 or px<upper: reject+=1; continue
 entry=px; entry_i=di[ed]; exitp=None; reason=''
 for j in range(entry_i+1,min(len(days),entry_i+11)):
  if not np.isfinite(H[c][j]): continue
  if L[c][j]<=entry*0.95: exitp=entry*0.95; reason='stop'; break
  if H[c][j]>=entry*1.08: exitp=entry*1.08; reason='target'; break
 if exitp is None:
  j=min(len(days)-1,entry_i+10); exitp=C[c][j] if np.isfinite(C[c][j]) else None; reason='time'
 if exitp is None: miss+=1; continue
 out.append(dict(signal=sd,c=c,entry_date=ed,entry=entry,ret=exitp/entry*(1-cost)*100-100,reason=reason))
print('events',len(ev),'used',len(out),'reject',reject,'miss',miss)
v=np.array([x['ret'] for x in out]); print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
import collections; print(collections.Counter(x['reason'] for x in out))
(R/'reports/zhihu_huimaqiang_1450_real.json').write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding='utf-8')
