# -*- coding: utf-8 -*-
"""博主稳定性筛选：n>=15，前后半段均为正。"""
import json,pickle,numpy as np
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";rows=json.loads((A/"weibo_kol/analysis2.json").read_text(encoding="utf-8"))["rows"]
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
def nxt(d):
 if d in di:return di[d]+1
 for i,x in enumerate(days):
  if x>d:return i
 return None
ev=[]
for r in rows:
 if not r.get("personal") or not ("20261001"<=r["date"]<="20261210"):continue
 i=nxt(r["date"])
 if i is None or i+1>=len(days):continue
 c=r["full"];O=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
 if not(np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1])):continue
 ev.append({**r,"entry":days[i],"t1":float((O[i+1]/O[i]-1)*100-0.36908)})
def st(rs):
 if not rs:return (0,0,0)
 v=np.array([x["t1"] for x in rs]);return (len(v),round(float((v>0).mean()*100),1),round(float(v.mean()),2))
out=[]
for b in {x["blogger"] for x in ev}:
 rs=[x for x in ev if x["blogger"]==b]
 if len(rs)<15:continue
 ds=sorted({x["date"] for x in rs});mid=ds[len(ds)//2]
 h1=[x for x in rs if x["date"]<mid];h2=[x for x in rs if x["date"]>=mid]
 a=st(rs);b1=st(h1);b2=st(h2)
 if a[1]>=53 and a[2]>0 and b1[1]>=50 and b2[1]>=50 and b1[2]>0 and b2[2]>0:
  out.append({"blogger":b,"all":a,"h1":b1,"h2":b2})
out.sort(key=lambda x:-x["all"][2]);print("stable",len(out));[print(x) for x in out]
