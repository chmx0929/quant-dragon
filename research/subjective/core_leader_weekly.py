# -*- coding: utf-8 -*-
"""主观研究：核心票龙头+近3期次数，低价长期持有，周三高开/高走减半，周四低开/低走加倍。"""
import csv,json,math,statistics
from datetime import datetime
from pathlib import Path
import pickle
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());DATES=sorted(M)
CORE=Path(r"E:/quant-dragon/research/theme_intraday/core_stock_library.csv")
def load_core(role="龙头",count_min=3):
 rows=list(csv.DictReader(CORE.open(encoding="utf-8-sig")))
 out=[]
 for r in rows:
  try:cnt=int(r["近3期核心次数(自动)"])
  except Exception:cnt=0
  if (role=="all" or r["角色"]==role) and cnt>=count_min:out.append(r)
 return out
def qfq(day,code,field="close"):
 try:return M[day][code][field]
 except Exception:return None
def weekday(d):return datetime.strptime(d,"%Y%m%d").weekday()
def run_stock(row,threshold=3.0,weekly=True,exec_mode="close",cost=0.0037):
 code=row["代码"];name=row["名称"];dates=DATES
 # find first signal after 750d history
 sig=None
 for i in range(750,len(dates)):
  d=dates[i];cl=qfq(d,code,"close")
  if cl is None:continue
  hi=max((qfq(dates[j],code,"high") or 0) for j in range(i-750,i))
  if hi and cl<=hi/threshold:
   sig=i;break
 if sig is None:return None
 entry_i=sig+1
 if entry_i>=len(dates):return None
 entry=qfq(dates[entry_i],code,"open")
 if not entry:return None
 cash=40000.0
 lot=int(cash//(entry*100))*100
 if lot<100:return None
 shares=lot;cash-=entry*shares*(1+cost)
 init=40000.0
 base_shares=shares;base_cash=cash
 trades=0
 for i in range(entry_i+1,len(dates)):
  d=dates[i];o=qfq(d,code,"open");c=qfq(d,code,"close");pc=qfq(dates[i-1],code,"close")
  if not o or not c or not pc:continue
  wd=weekday(d)
  if weekly and wd==2 and shares>=200 and (o>pc or c>o):
   sell=shares//2//100*100
   if sell>=100:
    px=c if exec_mode=="close" else (qfq(dates[i+1],code,"open") if i+1<len(dates) else c)
    cash+=px*sell*(1-cost);shares-=sell;trades+=1
  if weekly and wd==3 and (o<pc or c<o):
   target=shares*2;want=target-shares
   maxbuy=int(cash//(c*100))*100
   buy=min(want,maxbuy)
   if buy>=100:
    cash-=c*buy*(1-cost);shares+=buy;trades+=1
 final=shares*(qfq(dates[-1],code,"close") or 0)+cash
 bh=base_shares*(qfq(dates[-1],code,"close") or 0)+base_cash
 return {"code":code,"name":name,"theme":row["概念/板块"],"count":row["近3期核心次数(自动)"],"signal":dates[sig],"entry":dates[entry_i],"entry_price":round(entry,2),"trades":trades,"final":round(final,2),"return":round(final/init-1,4),"bh":round(bh/init-1,4),"shares":shares}
def stats(rs,key):
 if not rs:return {"n":0}
 v=[x[key] for x in rs];return {"n":len(v),"win":round(sum(1 for x in v if x>0)/len(v)*100,1),"mean":round(statistics.mean(v)*100,2),"median":round(statistics.median(v)*100,2)}
rows=load_core("龙头",3);print("selected",len(rows));allres=[]
for r in rows:
 z=run_stock(r,3.0,True,"close")
 if z:allres.append(z)
print("traded",len(allres));print(json.dumps(stats(allres,"return"),ensure_ascii=False))
print(json.dumps(stats(allres,"bh"),ensure_ascii=False))
for z in allres[:30]:print(z)
out={"selection":"龙头+近3期核心次数>=3+收盘<=750日最高/3","base":stats(allres,"return"),"bh":stats(allres,"bh"),"details":allres}
(R/"research/subjective/core_leader_weekly_result.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
