# -*- coding: utf-8 -*-
import json,pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");base=json.loads((R/"reports/v7_base_latest.json").read_text(encoding="utf-8"));idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes());days=sorted(idx);di={d:i for i,d in enumerate(days)}
C={d:idx[d]["close"] for d in days}
rows=[]
for t in base.get("trades") or []:
 d=str(t.get("d") or "");i=di.get(d,-1)
 if i<20: continue
 prev=i-1; ma20=np.mean([C[days[k]] for k in range(prev-19,prev+1)]) if prev>=19 else np.nan
 ma60=np.mean([C[days[k]] for k in range(prev-59,prev+1)]) if prev>=59 else np.nan
 rows.append({"d":d,"ret":float(t.get("ret") or 0),"above20":bool(np.isfinite(ma20) and C[days[prev]]>ma20),"above60":bool(np.isfinite(ma60) and C[days[prev]]>ma60)})
def st(rs):
 v=np.array([x["ret"] for x in rs]);return {"n":len(v),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"win":round(float((v>0).mean()*100),1)}
print("all",st(rows))
for k in ["above20","above60"]:
 for b in [True,False]: print(k,b,st([x for x in rows if x[k]==b]))
