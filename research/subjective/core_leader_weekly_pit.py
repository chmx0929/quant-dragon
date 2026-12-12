# -*- coding: utf-8 -*-
"""用历史核心库做动态选池（避免直接使用今天的核心票表），验证同一周规则。"""
import json,statistics,os
from datetime import datetime
from pathlib import Path
import pickle
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());DATES=sorted(M);H=json.loads((R/"artifacts/theme_intraday/core_history_full.json").read_text(encoding="utf-8"))["rows"]
import sys;sys.path.insert(0,str(R));from scripts import feishu_theme_core_sync as FC
meta=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());FC.TYPE_BY_CODE={str(x.get("ts_code")):x.get("type") for x in meta}
def q(d,c,f):
 try:return M[d][c][f]
 except Exception:return None
def signal(code,th):
 for i in range(750,len(DATES)):
  cl=q(DATES[i],code,"close")
  if cl is None:continue
  hi=max((q(DATES[j],code,"high") or 0) for j in range(i-750,i))
  if hi and cl<=hi/th:return i
 return None
def sim(code,sig,weekly=None,cost=0.0037):
 if weekly is None:weekly=os.environ.get("WEEKLY","1")=="1"
 ei=sig+1
 if ei>=len(DATES):return None
 px=q(DATES[ei],code,"open")
 if not px:return None
 cash=40000.;sh=int(cash//(px*100))*100
 if sh<100:return None
 cash-=px*sh*(1+cost);base_sh=sh;base_cash=cash;tr=0
 for i in range(ei+1,len(DATES)):
  d=DATES[i];o=q(d,code,"open");c=q(d,code,"close");pc=q(DATES[i-1],code,"close")
  if not o or not c or not pc:continue
  w=datetime.strptime(d,"%Y%m%d").weekday()
  if weekly and w==2 and sh>=200 and (o>pc or c>o):
   sell=sh//2//100*100
   if sell>=100:cash+=c*sell*(1-cost);sh-=sell;tr+=1
  if weekly and w==3 and (o<pc or c<o):
   buy=min(sh,int(cash//(c*100))*100)
   if buy>=100:cash-=c*buy*(1-cost);sh+=buy;tr+=1
 final=sh*(q(DATES[-1],code,"close") or 0)+cash
 bh=base_sh*(q(DATES[-1],code,"close") or 0)+base_cash
 return {"code":code,"signal":DATES[sig],"entry":DATES[ei],"trades":tr,"ret":final/40000-1,"bh":bh/40000-1}
themes={}
for x in H:
 if x.get("confirmed"):themes.setdefault(x["theme"],[]).append(x)
for x in themes.values():x.sort(key=lambda z:z["confirmed"])
entered=set();out=[]
for i,d in enumerate(DATES):
 if i<750:continue
 for theme,eps in themes.items():
  if FC.excluded(theme, eps[0].get("code","")):continue
  recent=[x for x in eps if x["confirmed"]<=d][-3:]
  if len(recent)<3:continue
  cnt={};latest={}
  for ep in recent:
   for c in ep["cores"]:cnt[c["code"]]=cnt.get(c["code"],0)+1
  for c in recent[-1]["cores"]:latest[c["code"]]=c["role"]
  for code,n in cnt.items():
   if n!=3 or latest.get(code)!="龙头" or code in entered:continue
   cl=q(d,code,"close")
   if cl is None:continue
   hi=max((q(DATES[j],code,"high") or 0) for j in range(i-750,i))
   if not hi or cl>hi/3:continue
   z=sim(code,i)
   if z:
    z["theme"]=theme;z["name"]=next((c.get("name","") for ep in recent for c in ep["cores"] if c["code"]==code),"");entered.add(code);out.append(z)
def st(rs,key):
 if not rs:return {"n":0}
 v=[x[key] for x in rs];return {"n":len(v),"win":round(sum(1 for x in v if x>0)/len(v)*100,1),"mean":round(statistics.mean(v)*100,2),"median":round(statistics.median(v)*100,2)}
res={"n":len(out),"ret":st(out,"ret"),"bh":st(out,"bh"),"details":out}
out=os.environ.get("OUT","core_leader_weekly_pit.json")
(R/"research/subjective"/out).write_text(json.dumps(res,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(res,ensure_ascii=False,indent=1)[:5000])
