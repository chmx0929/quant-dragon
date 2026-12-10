# -*- coding: utf-8 -*-
"""全量B站转录+UP A情绪条件检验。"""
import json,re,pickle,numpy as np,datetime
from pathlib import Path
R=Path(r"E:/quant-dragon");K=R/"artifacts/bili_contest";T=K/"transcripts"
meta={};title={}
for uid in ["3706966528494365","95391373"]:
 for x in json.loads((K/f"meta_{uid}.json").read_text(encoding="utf-8")):meta[x["bvid"]]=x;title[x["bvid"]]=x
trs={}
for p in T.glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8"));trs[d["bvid"]]=d
 except:pass
print("transcripts",len(trs),"chars",sum(len(d.get("transcript") or "") for d in trs.values()))
print("A",sum(1 for b in trs if meta.get(b,{}).get("uid")=="3706966528494365"),"B",sum(1 for b in trs if meta.get(b,{}).get("uid")=="95391373"))
# keyword counts
for label,kws in [("首板",["首板"]),("倍量",["倍量"]),("试盘",["试盘"]),("集合竞价",["集合竞价"]),("诱多",["诱多"]),("出货",["出货"]),("止损",["止损"]),("仓位",["仓位"])]:
 n=sum(1 for d in trs.values() if any(k in (d.get("transcript") or "") for k in kws));print(label,n)
# A titles stock map
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());n2={}
for c,n in names.items():
 nm=str(n).strip()
 if len(nm)>=2:n2.setdefault(nm,str(c))
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
def nxt(d):
 if d in di:return di[d]+1
 for i,x in enumerate(days):
  if x>d:return i
 return None
bull=["看多","反弹","机会","底部","上攻","看好","布局","加仓","低吸","修复"]
bear=["出货","诱多","风险","下跌","减仓","清仓","不碰","谨慎","套人","见顶"]
rows=[]
for b,d in trs.items():
 mt=meta.get(b,{});t=mt.get("title") or ""
 if mt.get("uid")!="3706966528494365" or "【观察】" not in t:continue
 dt=datetime.datetime.fromtimestamp(mt.get("pubdate") or 0).strftime("%Y%m%d");i=nxt(dt)
 if i is None or i+1>=len(days):continue
 raw=t.split("：",1)[-1];cs=[]
 for x in re.split(r"[、,，]",raw):
  x=x.strip()
  if x in n2:cs.append(n2[x])
  else:
   for nm,c in n2.items():
    if nm in x or x in nm:cs.append(c);break
 rs=[]
 for c in dict.fromkeys(cs):
  O=np.array([(m[dd].get(c) or {}).get("open") or np.nan for dd in days],float)
  if np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1]):rs.append(float((O[i+1]/O[i]-1)*100-.36908))
 if not rs:continue
 text=d.get("transcript") or "";score=sum(text.count(k) for k in bull)-sum(text.count(k) for k in bear)
 rows.append({"bvid":b,"date":dt,"ret":float(np.mean(rs)),"sent":score,"n":len(rs),"title":t[:120]})
print("A_observation",len(rows))
for lab,fn in [("ALL",lambda r:True),("BULL",lambda r:r["sent"]>0),("BEAR",lambda r:r["sent"]<0),("NEUTRAL",lambda r:r["sent"]==0)]:
 x=[r for r in rows if fn(r)]
 if x:
  v=np.array([r["ret"] for r in x]);print(lab,len(v),"win",round(float((v>0).mean()*100),1),"mean",round(float(v.mean()),2))
(K/"full_analysis.json").write_text(json.dumps({"transcripts":len(trs),"chars":sum(len(d.get("transcript") or "") for d in trs.values()),"A_obs":rows},ensure_ascii=False,indent=1),encoding="utf-8")
