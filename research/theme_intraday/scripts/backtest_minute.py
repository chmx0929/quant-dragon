# -*- coding: utf-8 -*-
"""盘中主题框架分钟级事件回测V1：主题启动日+前排涨停+容量弹性回踩VWAP。"""
import json,pickle,math,statistics
from pathlib import Path
import pandas as pd
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
TI=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def mainboard(c):
 c6=str(c)[:6]
 if str(names.get(c,"")).startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
THEMES=["华为昇腾","DeepSeek概念","AI视频","机器人概念","低空经济","半导体","证券","信创","同花顺算力主题精选","东数西算(算力)"]
code_of={x["name"]:x["ts_code"] for x in TI}
def theme_members(theme):return [c for c in (TM.get(code_of.get(theme,""),[]) or []) if c in names and mainboard(c)]
def daily_pct(code,d):
 try:
  i=MD.index(d);a=M[MD[i-1]][code]["close"];b=M[d][code]["close"];return b/a-1
 except Exception:return None
def avg_amt(code,d,n=20):
 try:
  i=MD.index(d);arr=[]
  for x in MD[max(0,i-n):i]:
   try:arr.append(M[x][code].get("amount",0) or 0)
   except Exception:pass
  return sum(arr)/len(arr) if arr else 0
 except Exception:return 0
def minute_buy(code,d,front_ok=None):
 f=R/"data/minute/by_stock"/f"{code.replace('.','_')}.parquet"
 if not f.exists():return None
 try:df=pd.read_parquet(f,columns=["trade_time","close","vol","amount"])
 except Exception:return None
 df["trade_time"]=pd.to_datetime(df["trade_time"]);df=df[df["trade_time"].dt.strftime("%Y%m%d")==d]
 if df.empty:return None
 df=df[(df["trade_time"].dt.strftime("%H:%M")>="10:00")&(df["trade_time"].dt.strftime("%H:%M")<="11:30")]
 if df.empty:return None
 df=df.copy();df["vwap"]=df["amount"].cumsum()/df["vol"].replace(0,float("nan")).cumsum()
 hit=df[df["close"]<=df["vwap"]*1.005]
 if hit.empty:return None
 return float(hit.iloc[0]["close"]),hit.iloc[0]["trade_time"].strftime("%H:%M")
events=[]
for theme in THEMES:
 mems=theme_members(theme)
 if len(mems)<5:continue
 rets=[];lims=[]
 for d in MD:
  vals=[];lim=0
  for c in mems:
   p=daily_pct(c,d)
   if p is not None:vals.append(p)
   if p is not None and p>=0.095:lim+=1
  rets.append(sum(vals)/len(vals) if vals else 0);lims.append(lim)
 last=-999
 for i in range(25,len(MD)):
  d=MD[i]
  if rets[i]<0.025 or sum(rets[i-5:i])>0.08:continue
  if lims[i]<1:continue
  if i-last<10:continue
  # 前排/容量
  cand=[(daily_pct(c,d),avg_amt(c,d),c) for c in mems if daily_pct(c,d) is not None]
  if not cand:continue
  front=max([x for x in cand if x[0]>=0.095] or cand,key=lambda x:x[1])[2]
  cap=max([x for x in cand if x[2]!=front],key=lambda x:x[1])
  if cap[1]<=0:continue
  ev={"theme":theme,"date":d,"front":front,"front_name":names.get(front,""),"cap":cap[2],"cap_name":names.get(cap[2],"")}
  events.append(ev);last=i
# 回测
trades=[];controls=[]
for e in events:
 d=e["date"];code=e["cap"]
 if d not in MD or code not in M[d]:continue
 idx=MD.index(d)
 if idx+1>=len(MD):continue
 nd=MD[idx+1]
 try:open0=M[d][code]["open"];exit1=M[nd][code]["open"]
 except Exception:continue
 if not open0 or not exit1:continue
 mb=minute_buy(code,d)
 if not mb:continue
 entry=mb[0];r=exit1/entry-1-0.0037
 trades.append({**e,"entry":entry,"entry_time":mb[1],"exit":exit1,"ret":r})
 # control: 当日开盘买，次日开盘卖
 controls.append({"theme":e["theme"],"date":d,"ret":exit1/open0-1-0.0037})
# stat
def stats(rows):
 if not rows:return {"n":0}
 rr=[x["ret"] for x in rows];return {"n":len(rr),"win":round(sum(1 for x in rr if x>0)/len(rr)*100,1),"mean":round(statistics.mean(rr)*100,2),"sum":round(sum(rr)*100,2),"mdd_proxy":round((max(rr)-min(rr))*100,1)}
out={"themes":THEMES,"events":len(events),"signal":stats(trades),"control":stats(controls),"by_theme":{},"trades":trades[:200]}
for t in THEMES:
 out["by_theme"][t]={"signal":stats([x for x in trades if x["theme"]==t]),"control":stats([x for x in controls if x["theme"]==t])}
(R/"reports").mkdir(exist_ok=True);(R/"reports/theme_intraday_backtest_v1.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
(R/"research/theme_intraday/backtest_v1.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print("events",len(events),"trades",len(trades));print("signal",out["signal"]);print("control",out["control"])
for t,v in out["by_theme"].items():print(t,v)
