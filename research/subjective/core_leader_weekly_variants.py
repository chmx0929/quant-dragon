# -*- coding: utf-8 -*-
"""核心票龙头低价周规则：定向变体（不做超大网格）。"""
import csv,json,statistics
from datetime import datetime
from pathlib import Path
import pickle
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());DATES=sorted(M);CORE=R/"research/theme_intraday/core_stock_library.csv"
def load(role,count_min):
 out=[]
 for r in csv.DictReader(CORE.open(encoding="utf-8-sig")):
  try:cnt=int(r["近3期核心次数(自动)"])
  except Exception:cnt=0
  if (role=="all" or r["角色"]==role) and cnt>=count_min:out.append(r)
 return out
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
def sim(row,sig,weekly=True,dm="total2",hm="or",lm="or",cost=0.0037):
 code=row["代码"];ei=sig+1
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
  high={"or":o>pc or c>o,"open":o>pc,"walk":c>o,"and":o>pc and c>o}[hm]
  low={"or":o<pc or c<o,"open":o<pc,"walk":c<o,"and":o<pc and c<o}[lm]
  if weekly and w==2 and high and sh>=200:
   sell=sh//2//100*100
   if sell>=100:cash+=c*sell*(1-cost);sh-=sell;tr+=1
  if weekly and w==3 and low:
   want=sh if dm=="total2" else sh*2
   buy=min(want,int(cash//(c*100))*100)
   if buy>=100:cash-=c*buy*(1-cost);sh+=buy;tr+=1
 final=sh*(q(DATES[-1],code,"close") or 0)+cash
 bh=base_sh*(q(DATES[-1],code,"close") or 0)+base_cash
 return {"code":code,"name":row["名称"],"theme":row["概念/板块"],"signal":DATES[sig],"entry":DATES[ei],"trades":tr,"ret":final/40000-1,"bh":bh/40000-1}
def st(rs,key="ret"):
 if not rs:return {"n":0}
 v=[x[key] for x in rs];return {"n":len(v),"win":round(sum(1 for x in v if x>0)/len(v)*100,1),"mean":round(statistics.mean(v)*100,2),"median":round(statistics.median(v)*100,2)}
variants=[("base","龙头",3,3.0,True,"total2","or","or")]
for name,role,count,th,weekly,dm,hm,lm in [
 ("weekly_off","龙头",3,3.0,False,"total2","or","or"),
 ("double_add2","龙头",3,3.0,True,"add2","or","or"),
 ("threshold_2","龙头",3,2.0,True,"total2","or","or"),
 ("threshold_1.5","龙头",3,1.5,True,"total2","or","or"),
 ("count_2","龙头",2,3.0,True,"total2","or","or"),
 ("role_mid","中军",3,3.0,True,"total2","or","or"),
 ("role_flex","弹性",3,3.0,True,"total2","or","or"),
 ("all_roles","all",3,3.0,True,"total2","or","or"),
 ("high_open","龙头",3,3.0,True,"total2","open","or"),
 ("high_walk","龙头",3,3.0,True,"total2","walk","or"),
 ("high_and","龙头",3,3.0,True,"total2","and","or"),
 ("low_open","龙头",3,3.0,True,"total2","or","open"),
 ("low_walk","龙头",3,3.0,True,"total2","or","walk"),
 ("low_and","龙头",3,3.0,True,"total2","or","and")]:variants.append((name,role,count,th,weekly,dm,hm,lm))
out=[]
for name,role,count,th,weekly,dm,hm,lm in variants:
 rows=load(role,count);sigmap={r["代码"]:signal(r["代码"],th) for r in rows}
 tr=[z for r in rows if (s:=sigmap.get(r["代码"])) is not None and (z:=sim(r,s,weekly,dm,hm,lm))]
 out.append({"variant":name,"role":role,"count":count,"threshold":th,"weekly":weekly,"double":dm,"high":hm,"low":lm,"stats":st(tr),"bh":st(tr,"bh"),"details":tr})
(R/"research/subjective/core_leader_weekly_variants.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps([{k:v for k,v in x.items() if k!="details"} for x in out],ensure_ascii=False,indent=1))
