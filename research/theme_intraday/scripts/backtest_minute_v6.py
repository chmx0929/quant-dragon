# -*- coding: utf-8 -*-
"""V6：过去核心票池 + 冷启动/竞价 + 资金回流确认 + 多出口。"""
import json,pickle,statistics,itertools
from pathlib import Path
import pandas as pd
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
H=json.loads((R/"research/theme_intraday/core_history_full.json").read_text(encoding="utf-8"));AUC=pickle.loads((R/"data/auction/auction_o.pkl").read_bytes());D=pickle.loads((R/"data/ths/ths_daily_full.pkl").read_bytes())
TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes());THEMES=["华为昇腾","DeepSeek概念","AI视频","低空经济","机器人概念","证券"]
code_of={x.get("name"):c for c,x in D.items()}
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
def auction_gain(code,d):
 try:
  i=MD.index(d);pc=M[MD[i-1]][code]["close"];c=AUC[d][code]["c"];return c/pc-1
 except Exception:return None
def idx_ret(theme,d,n):
 c=code_of.get(theme)
 if not c:return None
 x=D[c];dates=x["dates"];close=x["close"];mp={k:v for k,v in zip(dates,close)}
 try:i=MD.index(d);base=mp.get(MD[max(0,i-n)]);cur=mp.get(MD[i-1])
 except Exception:return None
 if base and cur:return cur/base-1
 return None
def entry(df,d,ft,mode):
 x=df[(df["d"]==d)&(df["hm"]>=max("10:00",ft))&(df["hm"]<="11:30")].copy()
 if x.empty:return None
 x["vwap"]=x["amount"].cumsum()/x["vol"].replace(0,float("nan")).cumsum()
 touch=None
 for k in x.index:
  if x.loc[k,"close"]<=x.loc[k,"vwap"]*1.005:touch=k;break
 if touch is None:return None
 if mode=="touch":return float(x.loc[touch,"close"]),x.loc[touch,"hm"]
 pos=x.index.get_loc(touch)
 for k in range(1,4):
  if pos+k>=len(x):break
  j=x.index[pos+k]
  if x.loc[j,"close"]>=x.loc[j,"vwap"]*1.005 and x.loc[j,"close"]>x.loc[touch,"close"]:
   if pos+k+1<len(x):
    jj=x.index[pos+k+1];return float(x.loc[jj,"open"]),x.loc[jj,"hm"]
   return float(x.loc[j,"close"]),x.loc[j]["hm"] if False else x.loc[j,"hm"]
 return None
def ret(code,i,ep,exitmode):
 try:
  if exitmode=="next_open":p=M[MD[i+1]][code]["open"]
  elif exitmode=="next_close":p=M[MD[i+1]][code]["close"]
  else:p=M[MD[i+3]][code]["close"]
  return p/ep-1-0.0037
 except Exception:return None
raw=[];bytheme={}
for theme in THEMES:
 eps=[x for x in H if x["theme"]==theme];eps.sort(key=lambda x:x["peak"])
 if len(eps)<2:continue
 allcodes=set(c["code"] for e in eps for c in e["cores"]);frames={c:load_frame(c) for c in allcodes}
 pool={};ptr=0;last=-999
 for i,d in enumerate(MD[:-1]):
  while ptr<len(eps) and eps[ptr]["peak"]<d:
   for c in eps[ptr]["cores"]:pool[c["code"]]=c["role"]
   ptr+=1
  if len(pool)<2 or i-last<10:continue
  if (idx_ret(theme,d,5) or 0)>0.05 or (idx_ret(theme,d,10) or 0)>0.10:continue
  front=None;ft=None
  for c in pool:
   if not mainboard(c):continue
   t=first_limit(frames,c,d)
   if not t or t<"09:35":continue
   if ft is None or t<ft:front=c;ft=t
  if not front:continue
  ag=auction_gain(front,d)
  if ag is None or ag>0.03:continue
  for role in ("中军","弹性"):
   cand=[c for c,r in pool.items() if r==role and c!=front]
   if not cand:continue
   code=max(cand,key=lambda c:max_amt(c,d));df=frames.get(code)
   if df is None:continue
   for em in ("touch","confirm"):
    mb=entry(df,d,ft,em)
    if not mb:continue
    ep,et=mb
    for xm in ("next_open","next_close","hold3"):
     r=ret(code,i,ep,xm)
     if r is not None:raw.append({"theme":theme,"date":d,"role":role,"front":names.get(front,front),"front_time":ft,"auction":round(ag*100,2),"code":code,"name":names.get(code,""),"entry_time":et,"entrymode":em,"exitmode":xm,"ret":r})
  last=i
def st(rs):
 rr=[x["ret"] for x in rs]
 if not rr:return {"n":0}
 return {"n":len(rr),"win":round(sum(1 for x in rr if x>0)/len(rr)*100,1),"mean":round(statistics.mean(rr)*100,2),"sum":round(sum(rr)*100,2),"train":(lambda q:{"n":len(q),"mean":round(statistics.mean(q)*100,2) if q else None})([x["ret"] for x in rs if x["date"]<="20241231"]),"test":(lambda q:{"n":len(q),"mean":round(statistics.mean(q)*100,2) if q else None})([x["ret"] for x in rs if x["date"]>"20241231"])}
out={"raw":len(raw),"variants":{},"details":raw[:400]}
for em,xm in itertools.product(("touch","confirm"),("next_open","next_close","hold3")):
 key=f"{em}|{xm}";out["variants"][key]=st([x for x in raw if x["entrymode"]==em and x["exitmode"]==xm])
for theme in THEMES:out.setdefault("by_theme",{})[theme]=st([x for x in raw if x["theme"]==theme])
(R/"research/theme_intraday/backtest_v6.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print(json.dumps({"raw":len(raw),"variants":out["variants"]},ensure_ascii=False,indent=1))
