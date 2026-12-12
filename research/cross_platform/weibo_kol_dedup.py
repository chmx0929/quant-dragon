# -*- coding: utf-8 -*-
"""旧文字样本按博主、日期和股票去重。导入即计算，不适用于按帖子及方向计样本的盘中台账。"""
import json,pickle,numpy as np,email.utils
from pathlib import Path
from collections import defaultdict
import scipy.stats as ss
R=Path(r"E:/quant-dragon");A=R/"artifacts";a=json.loads((A/"weibo_kol/analysis2.json").read_text(encoding="utf-8"));rows=a["rows"]
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
def next_i(date):
 if date in di:return di[date]+1
 for i,d in enumerate(days):
  if d>date:return i
 return None
# dedupe same blogger/date/code
seen=set();rr=[]
for r in rows:
 k=(r["uid"],r["date"],r["code"])
 if k in seen:continue
 seen.add(k);rr.append(r)
print("rows",len(rows),"dedup",len(rr))
def addret(rs):
 out=[]
 for r in rs:
  i=next_i(r["date"])
  if i is None or i+1>=len(days):continue
  c=r["full"];O=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
  if not(np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1])):continue
  x=dict(r);x["t1"]=float((O[i+1]/O[i]-1)*100);out.append(x)
 return out
ev=addret(rr)
def st(rs):
 if not rs:return {"n":0}
 v=np.array([x["t1"] for x in rs]);return {"n":len(v),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2)}
for label,fn in [("all",lambda x:True),("personal",lambda x:x["personal"]),("media",lambda x:not x["personal"])]: print(label,st([x for x in ev if fn(x)]))
# blogger n>=8
out=[]
for uid in {x["uid"] for x in ev}:
 rs=[x for x in ev if x["uid"]==uid]
 if len(rs)<8:continue
 s=st(rs);s.update(uid=uid,blogger=rs[0]["blogger"],personal=rs[0]["personal"],dates=sorted({x["date"] for x in rs}))
 out.append(s)
out.sort(key=lambda x:-x["n"])
print("bloggers")
for x in out[:20]:print(x)
# persistence split by date median per blogger
print("persistence")
for b in out:
 if not b["personal"] or b["n"]<12:continue
 rs=[x for x in ev if x["uid"]==b["uid"]];ds=sorted({x["date"] for x in rs});mid=ds[len(ds)//2]
 h1=[x for x in rs if x["date"]<mid];h2=[x for x in rs if x["date"]>=mid]
 if h1 and h2:
  print(b["blogger"],len(rs),"h1",st(h1),"h2",st(h2))
# daily personal consensus max
pers=defaultdict(set)
for r in rr:
 if r["personal"]:pers[(r["date"],r["code"])].add(r["uid"])
daily=defaultdict(list)
for (d,c),us in pers.items():daily[d].append((len(us),c))
for d in sorted(daily)[-8:]:
 print("daily",d,sorted(daily[d],reverse=True)[:5])
