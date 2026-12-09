import pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
codes=sorted({c for d in m for c in m[d] if not c.startswith(("688","689","300","301","302","8","4","920"))})
U={d:{x.get('ts_code') for x in (lim.get(d) or []) if x.get('limit')=='U'} for d in days}
n=0; hit=0
for i in range(5,len(days)-1):
 prev=set()
 for k in range(1,6): prev|=U.get(days[i-k]) or set()
 for c in codes:
  if c in prev: continue
  n+=1
  if c in U.get(days[i],set()): hit+=1
print('base events',n,'hits',hit,'rate%',round(hit/n*100,2))
