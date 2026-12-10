# -*- coding: utf-8 -*-
"""UP A 标题观察池：次日开盘买/再下一日开盘卖等权回测。"""
import json,re,pickle,datetime,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");K=R/"artifacts/bili_contest"
meta=json.loads((K/"meta_3706966528494365.json").read_text(encoding="utf-8"))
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
vids=[]
for v in meta:
 if v.get("charging"):continue
 t=v.get("title") or ""
 if "【观察】" not in t:continue
 d=datetime.datetime.fromtimestamp(v.get("pubdate") or 0).strftime("%Y%m%d")
 raw=t.split("：",1)[-1]
 cand=[x.strip() for x in re.split(r"[、,，]",raw) if x.strip()]
 codes=[]
 for x in cand:
  # exact or prefix match
  if x in n2:codes.append(n2[x]);continue
  for nm,c in n2.items():
   if nm in x or x in nm:
    codes.append(c);break
 codes=list(dict.fromkeys(codes))
 if codes:vids.append({"date":d,"title":t,"codes":codes,"bvid":v["bvid"]})
print("video_events",len(vids),"stock_mentions",sum(len(v["codes"]) for v in vids))
# per video returns
rows=[]
for v in vids:
 i=nxt(v["date"])
 if i is None or i+1>=len(days):continue
 rs=[]
 for c in v["codes"]:
  O=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float)
  if np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1]):rs.append(float((O[i+1]/O[i]-1)*100-0.36908))
 if rs:rows.append({"date":v["date"],"bvid":v["bvid"],"codes":v["codes"],"ret":float(np.mean(rs)),"n":len(rs)})
print("eval_videos",len(rows))
if rows:
 arr=np.array([r["ret"] for r in rows]);print("per_video win",round(float((arr>0).mean()*100),1),"mean",round(float(arr.mean()),2),"median",round(float(np.median(arr)),2))
 # daily portfolio equal weight videos
 by={}
 for r in rows:by.setdefault(r["date"],[]).append(r["ret"])
 drs=[float(np.mean(by[d])) for d in sorted(by)];v=np.array(drs);eq=1;peak=1;mdd=0
 for x in drs:eq*=1+x/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
 print("portfolio days",len(v),"cum",round((eq-1)*100,2),"mdd",round(mdd*100,2),"win",round(float((v>0).mean()*100),1),"range",min(by),max(by))
 out={"events":len(vids),"eval":len(rows),"per_video":{"win":round(float((arr>0).mean()*100),1),"mean":round(float(arr.mean()),2),"median":round(float(np.median(arr)),2)},"portfolio":{"days":len(v),"cum":round((eq-1)*100,2),"mdd":round(mdd*100,2),"win":round(float((v>0).mean()*100),1),"start":min(by),"end":max(by)},"rows":rows[:500]}
 (K/"upA_title_backtest.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
