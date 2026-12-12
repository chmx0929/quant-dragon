# -*- coding: utf-8 -*-
"""每周五用当时已确认的历史构建核心票库，再回测龙头低价长持周规则（不计成本/资金约束）。"""
import json,statistics,sys
from datetime import datetime
from pathlib import Path
import pickle
R=Path(r"E:/quant-dragon");sys.path.insert(0,str(R))
from scripts import feishu_theme_core_sync as FC
M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());DATES=sorted(M)
H=json.loads((R/"artifacts/theme_intraday/core_history_full.json").read_text(encoding="utf-8"))["rows"]
meta=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());FC.TYPE_BY_CODE={str(x.get("ts_code")):x.get("type") for x in meta}
themes={}
for x in H:
 if x.get("confirmed"):themes.setdefault(x["theme"],[]).append(x)
for v in themes.values():v.sort(key=lambda z:z["confirmed"])
def q(d,c,f):
 try:return M[d][c][f]
 except Exception:return None
def high3(code,i):
 return max((q(DATES[j],code,"high") or 0) for j in range(max(0,i-749),i))
snaps=[];seen=set();entries={}
for i,d in enumerate(DATES):
 if i<750 or datetime.strptime(d,"%Y%m%d").weekday()!=4:continue
 picks=[]
 for theme,eps in themes.items():
  if FC.excluded(theme,eps[0].get("code","")):continue
  recent=[x for x in eps if x["confirmed"]<=d][-3:]
  if len(recent)<3:continue
  cnt={};latest={}
  for ep in recent:
   for c in ep["cores"]:cnt[c["code"]]=cnt.get(c["code"],0)+1
  for c in recent[-1]["cores"]:latest[c["code"]]=c["role"]
  for code,n in cnt.items():
   if n!=3 or latest.get(code)!="龙头":continue
   cl=q(d,code,"close");hi=high3(code,i)
   if not cl or not hi or cl>hi/3:continue
   picks.append({"theme":theme,"code":code,"name":next((c.get("name","") for ep in recent for c in ep["cores"] if c["code"]==code),"")})
 if picks:
  snaps.append({"asof":d,"picks":picks})
  for p in picks:
   if p["code"] not in seen:
    j=i+1
    if j<len(DATES):seen.add(p["code"]);entries[p["code"]]=j
(R/"research/theme_intraday/core_weekly_pit.jsonl").write_text("\n".join(json.dumps(x,ensure_ascii=False) for x in snaps),encoding="utf-8")
def sim(code,ei,double_mode,weekly=True):
 px=q(DATES[ei],code,"open")
 if not px:return None
 units=1.0;cash=0.0;initial=px
 for k in range(ei+1,len(DATES)):
  d=DATES[k];o=q(d,code,"open");c=q(d,code,"close");pc=q(DATES[k-1],code,"close")
  if not o or not c or not pc:continue
  w=datetime.strptime(d,"%Y%m%d").weekday()
  if weekly and w==2 and (o>pc or c>o):
   sell=units/2;cash+=sell*c;units-=sell
  if weekly and w==3 and (o<pc or c<o):
   target=units*2 if double_mode=="total2" else units*3
   add=min(target-units,cash/c) if c else 0
   if add>0:
    cash-=add*c;units+=add
 final=units*(q(DATES[-1],code,"close") or 0)+cash
 return {"code":code,"entry":DATES[ei],"final":final,"ret":final/initial-1}
res={}
for dm in ("total2","add2"):
 rows=[z for c,ei in entries.items() if (z:=sim(c,ei,dm))];res[dm]={"n":len(rows),"ret":rows}
# buy hold baseline
bh=[]
for c,ei in entries.items():
 px=q(DATES[ei],c,"open");end=q(DATES[-1],c,"close")
 if px and end:bh.append({"code":c,"entry":DATES[ei],"ret":end/px-1})
def st(rs):
 v=[x["ret"] for x in rs]
 if not v:return {"n":0}
 return {"n":len(v),"win":round(sum(1 for x in v if x>0)/len(v)*100,1),"mean":round(statistics.mean(v)*100,2),"median":round(statistics.median(v)*100,2)}
out={"snapshots":len(snaps),"selected_unique":len(entries),"total2":st(res["total2"]["ret"]),"add2":st(res["add2"]["ret"]),"bh":st(bh),"details":res["total2"]["ret"]}
(R/"research/subjective/core_weekly_pit_backtest.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps({k:out[k] for k in ("snapshots","selected_unique","total2","add2","bh")},ensure_ascii=False,indent=1))
