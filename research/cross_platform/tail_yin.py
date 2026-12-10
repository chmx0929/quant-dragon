# -*- coding: utf-8 -*-
"""知乎尾阴战法（14:45-14:55买，次日+1%/-3%）初筛。"""
import pickle,numpy as np,json,time
from pathlib import Path
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
codes=sorted({c for d in m for c in m[d] if c.startswith(("60","00"))})
O={};H={};L={};C={};P={}
for c in codes:
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 P[c]=np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float)
def sma(x,n,m):
 out=np.full_like(x,np.nan);prev=np.nan
 for i,v in enumerate(x):
  if not np.isfinite(v):
   out[i]=prev;continue
  if not np.isfinite(prev): out[i]=v
  else: out[i]=(m*v+(n-m)*prev)/n
  prev=out[i]
 return out
def ema(x,n):
 out=np.full_like(x,np.nan);prev=np.nan
 a=2/(n+1)
 for i,v in enumerate(x):
  if not np.isfinite(v): out[i]=prev;continue
  out[i]=v if not np.isfinite(prev) else a*v+(1-a)*prev
  prev=out[i]
 return out
cost=0.0036908; events=[]
t0=time.time()
for ci,c in enumerate(codes,1):
 try:
  cl=C[c];hi=H[c];lo=L[c];op=O[c]
  llv26=np.array([np.nanmin(lo[max(0,i-25):i+1]) if i>=25 else np.nan for i in range(len(cl))])
  hhv26=np.array([np.nanmax(hi[max(0,i-25):i+1]) if i>=25 else np.nan for i in range(len(cl))])
  a1=(cl-llv26)/(hhv26-llv26)*100
  a2=sma(sma(a1,3,1),3,1);a3=ema(a2,5);a5=3*a2-2*a3
  llv9=np.array([np.nanmin(lo[max(0,i-8):i+1]) if i>=8 else np.nan for i in range(len(cl))])
  hhv9=np.array([np.nanmax(hi[max(0,i-8):i+1]) if i>=8 else np.nan for i in range(len(cl))])
  a6=(cl-llv9)/(hhv9-llv9)*100
  a7=sma(sma(a6,3,1),3,1);a8=sma(a7,3,1)
  llv36=np.array([np.nanmin(lo[max(0,i-35):i+1]) if i>=35 else np.nan for i in range(len(cl))])
  hhv30=np.array([np.nanmax(hi[max(0,i-29):i+1]) if i>=29 else np.nan for i in range(len(cl))])
  a12=ema((cl-llv36)/(hhv30-llv36)*4,4)*25
  a13=a12>90
  a14=cl/np.roll(cl,1)<1.03
  a15=np.array([a13[max(0,i-9):i+1].sum() for i in range(len(cl))])
  for i in range(40,len(days)-2):
   if not (np.isfinite(a13[i]) and a13[i] and a15[i]==2 and a15[i-1]==1): continue
   if not (cl[i]<op[i] and cl[i-2]<=op[i-2]): continue
   if not np.isfinite(cl[i]) or cl[i]<=0: continue
   entry=cl[i]  # 14:45-14:55近似收盘
   # T+1: target +1% or stop -3%; stop first if both
   x=hi[i+1];y=lo[i+1]
   if not np.isfinite(x) or not np.isfinite(y): continue
   if y<=entry*0.97: exitp=entry*0.97; reason='stop'
   elif x>=entry*1.01: exitp=entry*1.01; reason='target'
   else: exitp=C[c][i+1] if np.isfinite(C[c][i+1]) else None; reason='time'
   if exitp is None: continue
   events.append({'d':days[i],'c':c,'entry':entry,'ret':exitp/entry*(1-cost)*100-100,'reason':reason})
 except Exception as e: pass
 if ci%500==0: print(ci,len(codes),'events',len(events),'sec',round(time.time()-t0,1),flush=True)
print('DONE events',len(events),flush=True)
if events:
 v=np.array([e['ret'] for e in events]);print('mean',round(float(v.mean()),2),'median',round(float(np.median(v)),2),'win',round(float((v>0).mean()*100),1))
 import collections;print(collections.Counter(e['reason'] for e in events))
 (R/'reports/tail_yin_events.json').write_text(json.dumps(events,ensure_ascii=False,indent=1),encoding='utf-8')
