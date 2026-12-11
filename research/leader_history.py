# -*- coding: utf-8 -*-
"""历史概念/主题行情龙头复盘：行情段内涨得最早+涨幅最大的股票。"""
import pickle,json,datetime
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon")
# prices
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());mdate=sorted(m);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
def eligible(code):
 nm=str(names.get(code,""));c6=str(code)[:6]
 if nm.startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
# concepts
C=pickle.loads((R/"data/ths/concept_daily_585.pkl").read_bytes())
TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def stocks_episode(codes,start,end):
 out=[]
 for code in codes:
  try:
   a=m[start][code]["close"];b=m[end][code]["close"]
  except Exception:continue
  if not a or not b or a<=0:continue
  # first +10% and first limit after start
  first=None; firstlim=None; peak=b; peakd=end
  for d in mdate:
   if d<start or d>end:continue
   try:c=m[d][code]["close"]
   except Exception:continue
   if c<=0:continue
   if first is None and c/a-1>=0.10:first=d
   if firstlim is None and c/a-1>=0.095:firstlim=d
   if c>peak:peak=c;peakd=d
  g=peak/a-1
  out.append({"code":code,"name":str(names.get(code,"")),"gain":g,"first":first,"first_limit":firstlim,"peak_date":peakd})
 return out
def leader(rows):
 if not rows:return None
 lifts=[r for r in rows if r["gain"]>0]
 if not lifts:return None
 # earliest +10% among positive gainers
 fs=[r for r in lifts if r["first"]]
 if not fs:return max(lifts,key=lambda x:x["gain"])
 fmin=min(r["first"] for r in fs)
 # candidates broke within 3 trading days of earliest
 dayidx={d:i for i,d in enumerate(mdate)}
 early=[r for r in fs if dayidx.get(r["first"],9999)-dayidx.get(fmin,9999)<=3]
 pool=early or fs
 # prefer max gain, then earliest
 return max(pool,key=lambda x:(x["gain"],-(dayidx.get(x["first"],9999))))
# zigzag episodes
def episodes(dates,close,threshold=0.10,drawdown=0.07):
 out=[];mode=None;low=None;peak=None;lowd=None
 for i,c in enumerate(close):
  d=dates[i]
  if mode is None:mode="down";low=c;lowd=d;continue
  if mode=="down":
   if c<low:low=c;lowd=d
   elif c>=low*(1+threshold):
    mode="up";peak=c;peakd=d
  else:
   if c>peak:peak=c;peakd=d
   elif c<=peak*(1-drawdown):
    out.append((lowd,peakd,peak/low-1,peakd))
    mode="down";low=c;lowd=d
 if mode=="up":out.append((lowd,peakd,peak/low-1,peakd))
 return out
# dates align: concept has own dates; market dates subset
conc={}
for theme,x in C.items():
 dates=x["dates"];close=x["close"];members=TM.get(str(x.get("code")),[])
 # use market date index for zigzag; concept dates may include non-market? use all
 idx={d:i for i,d in enumerate(dates)}
 for lowd,peakd,g,pk in episodes(dates,close):
  if g<0.25:continue
  if lowd not in m or peakd not in m:continue
  rows=stocks_episode([c for c in members if c in names],lowd,peakd)
  ld=leader(rows)
  if not ld:continue
  conc[(theme,lowd,peakd)]={"theme":theme,"start":lowd,"peak":peakd,"index_gain":g,"leader":ld["name"],"leader_code":ld["code"],"leader_gain":ld["gain"],"leader_first":ld["first"],"n_members":len(rows)}
rows=sorted(conc.values(),key=lambda x:-x["index_gain"])
(R/"reports").mkdir(exist_ok=True);(R/"reports/leader_history.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
print("episodes",len(rows))
for x in rows[:30]:print(x["start"],x["peak"],round(x["index_gain"]*100,1),x["theme"],"=>",x["leader"],x["leader_code"],round(x["leader_gain"]*100,1),x["leader_first"])
