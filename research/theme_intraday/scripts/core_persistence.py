# -*- coding: utf-8 -*-
"""过去核心票在后续行情中的表现：事件研究（非可交易，起点含事后识别）。"""
import json,pickle,statistics
from pathlib import Path
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
H=json.loads((R/"research/theme_intraday/core_history_full.json").read_text(encoding="utf-8"));TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def mainboard(c):
 c6=str(c)[:6]
 if str(names.get(c,"")).startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
def ret(code,s,e):
 try:return M[e][code]["close"]/M[s][code]["close"]-1
 except Exception:return None
by={};rows=[]
themes={}
for x in H:themes.setdefault(x["theme"],[]).append(x)
for theme,eps in themes.items():
 eps.sort(key=lambda z:z["start"])
 prior={}
 for j,x in enumerate(eps):
  if j>0 and prior:
   codes=list(prior)
   core=[ret(c,x["start"],x["peak"]) for c in codes]
   core=[z for z in core if z is not None]
   # 当前成员全集（当前概念成员，含前视）
   mems=[c for c in TM.get(x.get("code",""),[]) if c in names and mainboard(c)]
   allr=[ret(c,x["start"],x["peak"]) for c in mems]
   allr=[z for z in allr if z is not None]
   if core and allr:
    rows.append({"theme":theme,"start":x["start"],"peak":x["peak"],"summer_index_gain":x["index_gain"],"n_core":len(core),"core_mean":statistics.mean(core),"all_mean":statistics.mean(allr),"diff":statistics.mean(core)-statistics.mean(allr)})
    by.setdefault(theme,[]).append(rows[-1])
  # 记录本次核心，供后续
  for c in x["cores"]:prior[c["code"]]=c["role"]
def st(rs):
 if not rs:return {"n":0}
 return {"n":len(rs),"core_mean":round(statistics.mean([x["core_mean"] for x in rs])*100,2),"all_mean":round(statistics.mean([x["all_mean"] for x in rs])*100,2),"diff":round(statistics.mean([x["diff"] for x in rs])*100,2),"win":round(sum(1 for x in rs if x["diff"]>0)/len(rs)*100,1)}
out={"n":len(rows),"overall":st(rows),"by_theme":{k:st(v) for k,v in by.items() if len(v)>=3},"samples":rows[:500]}
(R/"research/theme_intraday/core_persistence.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps({"n":out["n"],"overall":out["overall"],"themes":len(out["by_theme"])},ensure_ascii=False,indent=1))
