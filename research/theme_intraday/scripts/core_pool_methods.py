# -*- coding: utf-8 -*-
"""比较核心票池的几种取法：全部历史/最近一期/最近两期/重复出现/最近+重复/衰减。"""
import json,pickle,statistics,collections
from pathlib import Path
R=Path(r"E:/quant-dragon背");R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
H=json.loads((R/"research/theme_intraday/core_history_full.json").read_text(encoding="utf-8"));TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def ret(c,s,e):
 try:return M[e][c]["close"]/M[s][c]["close"]-1
 except Exception:return None
themes={}
for x in H:themes.setdefault(x["theme"],[]).append(x)
methods=["all_prior","latest","last2","repeat2","latest_plus_repeat","decay"]
agg={m:[] for m in methods}
for theme,eps in themes.items():
 eps.sort(key=lambda x:x["start"])
 for j in range(2,len(eps)):
  x=eps[j];prior=eps[:j]
  counts=collections.Counter()
  for e in prior:
   for c in e["cores"]:counts[c["code"]]+=1
  pools={
   "all_prior":set(counts),
   "latest":{c["code"] for c in prior[-1]["cores"]},
   "last2":{c["code"] for e in prior[-2:] for c in e["cores"]},
   "repeat2":{c for c,n in counts.items() if n>=2},
   "latest_plus_repeat":{c["code"] for c in prior[-1]["cores"]}|{c for c,n in counts.items() if n>=2},
  }
  # 衰减：越近权重越高，取前4
  score=collections.defaultdict(float)
  for age,e in enumerate(reversed(prior)):
   for c in e["cores"]:score[c["code"]]+=0.5**age
  pools["decay"]=set(sorted(score,key=score.get,reverse=True)[:4])
  try:base=[ret(c,x["start"],x["peak"]) for c in TM.get(x.get("code",""),[]) if c in names]
  except Exception:continue
  base=[z for z in base if z is not None]
  if not base:continue
  for m,codes in pools.items():
   rr=[ret(c,x["start"],x["peak"]) for c in codes];rr=[z for z in rr if z is not None]
   if rr:agg[m].append({"theme":theme,"diff":statistics.mean(rr)-statistics.mean(base),"core":statistics.mean(rr),"all":statistics.mean(base)})
out={}
for m,rs in agg.items():
 out[m]={"n":len(rs),"core":round(statistics.mean([x["core"] for x in rs])*100,2),"all":round(statistics.mean([x["all"] for x in rs])*100,2),"diff":round(statistics.mean([x["diff"] for x in rs])*100,2),"win":round(sum(1 for x in rs if x["diff"]>0)/len(rs)*100,1)}
print(json.dumps(out,ensure_ascii=False,indent=1))
(R/"research/theme_intraday/core_pool_methods.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
