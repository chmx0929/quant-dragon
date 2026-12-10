# -*- coding: utf-8 -*-
"""炸板反包：昨日触板未封，今日封板，次日开盘买，T+2开盘卖。"""
import pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
O={};H={};C={};P={}
for c in codes:
 O[c]=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 H[c]=np.array([(m[d].get(c) or {}).get("high") or np.nan for d in days],float)
 C[c]=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 P[c]=np.array([(m[d].get(c) or {}).get("pct_chg") or np.nan for d in days],float)
cost=0.0036908;rets=[]
for i in range(3,len(days)-3):
 for c in codes:
  pc=C[c][i-2]
  if not (np.isfinite(pc) and pc>0 and np.isfinite(P[c][i-1]) and np.isfinite(H[c][i-1]) and np.isfinite(P[c][i])): continue
  if not ((H[c][i-1]/pc-1)*100>=9.5 and P[c][i-1]<9.5 and P[c][i]>=9.5): continue
  entry=O[c][i+1];exitp=O[c][i+2]
  if not (np.isfinite(entry) and np.isfinite(exitp) and entry>0): continue
  if entry/C[c][i]-1>=0.095: continue
  rets.append(exitp/entry*(1-cost)*100-100)
v=np.array(rets);print("n",len(v),"mean",round(float(v.mean()),2),"median",round(float(np.median(v)),2),"win",round(float((v>0).mean()*100),1))
