# -*- coding: utf-8 -*-
"""P01 正交维度扫描：市场结构/板块/换手/日历。只做分组初筛，不改P01。"""
import pickle,json,numpy as np
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes());ind=pickle.loads((R/"research/selection_lab/industry_map.pkl").read_bytes());base=json.loads((R/"reports/v7_base_latest.json").read_text(encoding="utf-8"));days=sorted(m);di={d:i for i,d in enumerate(days)}
U={d:{x.get("ts_code") for x in (lim.get(d) or []) if x.get("limit")=="U"} for d in days}
# board height
height={};prev={}
for d in days:
 h={};cur=U.get(d,set())
 for c in cur:
  h[c]=(prev.get(c) or 0)+1
 height[d]=h;prev=h
# failed boards count
failed={}
for d in days:
 n=0
 for c,x in m.get(d,{}).items():
  if c in U.get(d,set()): continue
  pc=x.get("pre_close") or 0;hi=x.get("high") or 0
  if pc>0 and hi/pc-1>=0.095: n+=1
 failed[d]=n
# promotion: yesterday first boards -> today U
promo={}
for i,d in enumerate(days):
 if i==0: promo[d]=np.nan;continue
 y=days[i-1];firsts=[c for c in U.get(y,set()) if height.get(y,{}).get(c,0)==1]
 if not firsts: promo[d]=np.nan
 else:
  ok=sum(1 for c in firsts if c in U.get(d,set()));promo[d]=ok/len(firsts)
# sector U count
secu={}
for d in days:
 cnt=defaultdict(int)
 for c in U.get(d,set()):
  s=ind.get(c)
  if s: cnt[s]+=1
 secu[d]=cnt
def stat(rs):
 if not rs: return {"n":0}
 v=np.array([x["ret"] for x in rs]);return {"n":len(v),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"win":round(float((v>0).mean()*100),1)}
rows=[]
for t in base.get("trades") or []:
 d=str(t["d"]);i=di.get(d)
 if i is None or i<2: continue
 c=t["c"];q=m[d].get(c) or {}
 pc=q.get("turnover_rate");s=t.get("sector")
 mh=max(height[d].values()) if height[d] else 0
 rows.append({"d":d,"c":c,"ret":float(t.get("ret") or 0),"sector":s,
  "max_height":mh,"n2":sum(1 for v in height[d].values() if v>=2),
  "n_first":sum(1 for v in height[d].values() if v==1),
  "failed":failed[d],"zhaban":failed[d]/(len(U.get(d,set()))+failed[d]) if (len(U.get(d,set()))+failed[d]) else np.nan,
  "promo":promo[d],"sector_u":secu[d].get(s,0),"turnover":pc,
  "dow":__import__("datetime").datetime.strptime(d,"%Y%m%d").weekday(),
  "month":int(d[4:6])})
print("all",stat(rows))
def split(key,label):
 vals=[x[key] for x in rows if np.isfinite(x[key])]
 if not vals: return
 med=float(np.median(vals));print(label,"median",round(med,3))
 for name,fn in [("low",lambda x:x[key]<=med),("high",lambda x:x[key]>med)]: print(" ",name,stat([x for x in rows if np.isfinite(x[key]) and fn(x)]))
for key,label in [("max_height","max_height"),("n2","n2"),("n_first","n_first"),("failed","failed"),("zhaban","zhaban_rate"),("promo","promo"),("sector_u","sector_u"),("turnover","turnover"),("month","month")]: split(key,label)
# dow categorical
for dw in range(5): print("dow",dw,stat([x for x in rows if x["dow"]==dw]))
out={"n":len(rows),"all":stat(rows),"rows":rows}
(R/"reports/p01_orthogonal_scan.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
