# -*- coding: utf-8 -*-
"""V7：只用最近一期行情核心票（替换而非累计），分钟首板+回踩VWAP。"""
import json,pickle,statistics
from pathlib import Path
import pandas as pd
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
H=json.loads((R/"research/theme_intraday/core_history_full.json").read_text(encoding="utf-8"))
THEMES=["华为昇腾","DeepSeek概念","AI视频","低空经济","机器人概念","证券"]
def mainboard(c):return str(c)[:6].startswith(("600","601","603","605","000","001","002","003"))
def load_frame(c):
 f=R/"data/minute/by_stock"/f"{c.replace('.','_')}.parquet"
 if not f.exists():return None
 try:df=pd.read_parquet(f,columns=["trade_time","open","close","vol","amount"])
 except Exception:return None
 df["trade_time"]=pd.to_datetime(df["trade_time"]);df["d"]=df["trade_time"].dt.strftime("%Y%m%d");df["hm"]=df["trade_time"].dt.strftime("%H:%M");return df
def pct(code,d):
 try:
  i=MD.index(d);return M[d][code]["close"]/M[MD[i-1]][code]["close"]-1
 except Exception:return None
def max_amt(c,d,n=20):
 try:
  i=MD.index(d);return sum((M[x].get(c) or {}).get("amount",0) or 0 for x in MD[max(0,i-n):i])/min(n,i)
 except Exception:return 0
def first_limit(fr,code,d):
 df=fr.get(code)
 if df is None:return None
 try:i=MD.index(d)
 except ValueError:return None
 if i==0:return None
 try:pc=M[MD[i-1]][code]["close"]
 except Exception:return None
 x=df[(df["d"]==d)&(df["hm"]>="09:30")&(df["hm"]<="10:30")]
 if x.empty:return None
 hit=x[x["close"]/pc-1>=0.095]
 return None if hit.empty else hit.iloc[0]["hm"]
def entry(df,d,front_time):
 x=df[(df["d"]==d)&(df["hm"]>=max("10:00",front_time))&(df["hm"]<="11:30")]
 if x.empty:return None
 x=x.copy();x["vwap"]=x["amount"].cumsum()/x["vol"].replace(0,float("nan")).cumsum()
 hit=x[x["close"]<=x["vwap"]*1.005]
 return None if hit.empty else (float(hit.iloc[0]["close"]),hit.iloc[0]["hm"])
by={};trades=[]
for theme in THEMES:
 eps=[x for x in H if x["theme"]==theme];eps.sort(key=lambda x:x["peak"])
 if len(eps)<2:continue
 # 每段行情结束后，把该段核心票加入可用池
 pool={};ptr=0;frames={}
 # 先把所有可能核心票的分钟加载
 allcodes=set(c["code"] for e in eps for c in e["cores"])
 for c in allcodes:frames[c]=load_frame(c)
 last=-999
 for i,d in enumerate(MD):
  while ptr<len(eps) and eps[ptr]["peak"]<d:
   pool={c["code"]:c["role"] for c in eps[ptr]["cores"]}
   ptr+=1
  if len(pool)<2:continue
  if i+1>=len(MD):continue
  if i-last<5:continue
  front=None;ft=None
  for c in pool:
   if not mainboard(c):continue
   t=first_limit(frames,c,d)
   if t and (ft is None or t<ft):front=c;ft=t
  if not front:continue
  for role in ("中军","弹性"):
   cand=[c for c,r in pool.items() if r==role and c!=front]
   if not cand:continue
   code=max(cand,key=lambda c:max_amt(c,d));df=frames.get(code)
   if df is None:continue
   mb=entry(df,d,ft)
   if not mb:continue
   ep,et=mb;exitp=M[MD[i+1]][code]["open"];r=exitp/ep-1-0.0037
   trades.append({"theme":theme,"date":d,"role":role,"front":front,"front_name":names.get(front,""),"code":code,"name":names.get(code,""),"entry":ep,"entry_time":et,"ret":r})
  last=i
def st(rs):
 rr=[x["ret"] for x in rs]
 if not rr:return {"n":0}
 return {"n":len(rr),"win":round(sum(1 for x in rr if x>0)/len(rr)*100,1),"mean":round(statistics.mean(rr)*100,2),"sum":round(sum(rr)*100,2)}
for t in THEMES:by[t]=st([x for x in trades if x["theme"]==t])
out={"trades":len(trades),"overall":st(trades),"by_theme":by,"details":trades[:300]}
(R/"research/theme_intraday/backtest_v7.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print(json.dumps({"trades":len(trades),"overall":out["overall"],"by_theme":by},ensure_ascii=False,indent=1))
