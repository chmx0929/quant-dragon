# -*- coding: utf-8 -*-
"""H01 尾盘回马枪：事件补 exit_date + 单仓组合初算。"""
import json,pickle,numpy as np,pandas as pd
from pathlib import Path
R=Path(r"E:/quant-dragon"); ev=json.loads((R/"reports/zhihu_huimaqiang_1450_real.json").read_text(encoding="utf-8"))
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
C={};H={};L={}
def load(c):
 if c in C: return
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 L[c]=np.array([(m[d].get(c) or {}).get("low") or np.nan for d in days],float)
out=[]
for e in ev:
 c=e['c']; load(c); entry=e['entry']; i=di[e['entry_date']]; exitp=None; reason=''; xd=None
 for j in range(i+1,min(len(days),i+11)):
  if L[c][j]<=entry*0.95: exitp=entry*0.95; reason='stop'; xd=days[j]; break
  if H[c][j]>=entry*1.08: exitp=entry*1.08; reason='target'; xd=days[j]; break
 if exitp is None:
  j=min(len(days)-1,i+10); exitp=C[c][j]; reason='time'; xd=days[j]
 out.append(dict(e,exit_date=xd,exit_px=exitp,reason=reason))
# 单仓：按 entry_date 排序，若已有持仓到 exit_date，跳过/顺延？这里跳过
out.sort(key=lambda x:x['entry_date'])
trades=[]; cur_exit=''
for e in out:
 if e['entry_date'] <= cur_exit: continue
 trades.append(e); cur_exit=e['exit_date']
print('events',len(out),'portfolio trades',len(trades))
eq=1.0; peak=1.0; mdd=0
for e in trades:
 eq*=1+e['ret']/100; peak=max(peak,eq); mdd=min(mdd,eq/peak-1)
print('final',round(eq,3),'net%',round((eq-1)*100,2),'mdd%',round(mdd*100,2),'win',round(sum(1 for e in trades if e['ret']>0)/len(trades)*100,1))
import collections; print(collections.Counter(e['reason'] for e in trades))
(R/'reports/huimaqiang_portfolio.json').write_text(json.dumps({'trades':trades,'final_equity':eq,'net_pct':(eq-1)*100,'mdd_pct':mdd*100},ensure_ascii=False,indent=1),encoding='utf-8')
