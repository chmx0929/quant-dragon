# -*- coding: utf-8 -*-
"""无前视每周核心库：对比选池与买卖方法（不计成本）。"""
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
def snapshots(role,count_min,threshold):
 entries={};snaps=0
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
    if n<count_min or (role!="all" and latest.get(code)!=role):continue
    cl=q(d,code,"close");hi=max((q(DATES[j],code,"high") or 0) for j in range(i-750,i))
    if cl and hi and cl<=hi/threshold and code not in entries and i+1<len(DATES):
     entries[code]=i+1;picks.append(code)
  if picks:snaps+=1
 return entries,snaps
def run(code,ei,method):
 px=q(DATES[ei],code,"open")
 if not px:return None
 units=1.;cash=0.;initial=px
 if method=="buy_thu_low":
  units=0.;cash=1.
  for k in range(ei,len(DATES)):
   d=DATES[k];o=q(d,code,"open");c=q(d,code,"close");pc=q(DATES[k-1],code,"close")
   if not o or not c or not pc:continue
   if datetime.strptime(d,"%Y%m%d").weekday()==3 and (o<pc or c<o):
    units=initial/cash if False else 1.;cash=0.;initial=c;break
  else:return None
 for k in range(ei+1,len(DATES)):
  d=DATES[k];o=q(d,code,"open");c=q(d,code,"close");pc=q(DATES[k-1],code,"close")
  if not o or not c or not pc:continue
  w=datetime.strptime(d,"%Y%m%d").weekday();high=(o>pc or c>o);low=(o<pc or c<o)
  if w==2 and high:
   if method=="sell_half":cash+=units/2*c;units/=2
   elif method=="sell_all":cash+=units*c;units=0
   elif method in ("weekly2","weekly3","weekly_open"):
    if method=="weekly_open" and not (o>pc):continue
    cash+=units/2*c;units/=2
  if w==3 and low and method in ("weekly2","weekly3","weekly_open"):
   target=units*2 if method=="weekly2" else units*3
   add=min(target-units,cash/c) if c else 0
   if add>0:cash-=add*c;units+=add
 final=units*(q(DATES[-1],code,"close") or 0)+cash
 return final/initial-1
def st(v):
 if not v:return {"n":0}
 return {"n":len(v),"win":round(sum(1 for x in v if x>0)/len(v)*100,1),"mean":round(statistics.mean(v)*100,2),"median":round(statistics.median(v)*100,2)}
methods=["hold","sell_half","sell_all","weekly2","weekly3","weekly_open","buy_thu_low"]
selects=[("base","龙头",3,3.0),("龙头_count2","龙头",2,3.0),("中军_count3","中军",3,3.0),("弹性_count3","弹性",3,3.0),("all_count3","all",3,3.0),("龙头_price2","龙头",3,2.0),("龙头_price1.5","龙头",3,1.5)]
out=[]
for name,role,count,th in selects:
 entries,snaps=snapshots(role,count,th)
 for m in methods:
  vals=[z for c,ei in entries.items() if (z:=run(c,ei,m)) is not None]
  out.append({"selection":name,"method":m,"snapshots":snaps,"stocks":len(entries),**st(vals)})
(R/"research/subjective/pit_weekly_method_compare.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(out,ensure_ascii=False,indent=1))
