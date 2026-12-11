# -*- coding: utf-8 -*-
"""盘中主题框架V2：按角色核心票，分钟首板触发+回踩VWAP，剔除全量成员/当日全天前视。"""
import json,pickle,statistics
from pathlib import Path
import pandas as pd
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
CFG=json.loads((R/"research/theme_intraday/theme_config.json").read_text(encoding="utf-8"))
TI=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());LD={}
for x in TI:LD.setdefault(x.get("name",""),x.get("list_date") or "19000101")
def date_of(t):return t.strftime("%Y%m%d")
def mainboard(c):return str(c)[:6].startswith(("600","601","603","605","000","001","002","003"))
def load_frame(c):
 f=R/"data/minute/by_stock"/f"{c.replace('.','_')}.parquet"
 if not f.exists():return None
 try:df=pd.read_parquet(f,columns=["trade_time","close","vol","amount"])
 except Exception:return None
 df["trade_time"]=pd.to_datetime(df["trade_time"]);df["d"]=df["trade_time"].dt.strftime("%Y%m%d");df["hm"]=df["trade_time"].dt.strftime("%H:%M")
 return df
def max_amt(c,d,n=20):
 try:
  i=MD.index(d);return sum((M[x].get(c) or {}).get("amount",0) or 0 for x in MD[max(0,i-n):i])/min(n,i)
 except Exception:return 0
def pct(code,d):
 try:
  i=MD.index(d);return M[d][code]["close"]/M[MD[i-1]][code]["close"]-1
 except Exception:return None
def first_limit(frames,code,d):
 df=frames.get(code)
 if df is None:return None
 try:i=MD.index(d)
 except ValueError:return None
 if i==0:return None
 try:pc=M[MD[i-1]][code]["close"]
 except Exception:return None
 x=df[df["d"]==d]
 x=x[(x["hm"]>="09:30")&(x["hm"]<="10:30")]
 if x.empty:return None
 hit=x[x["close"]/pc-1>=0.095]
 if hit.empty:return None
 return hit.iloc[0]["hm"]
def minute_entry(df,d,front_time,candidate):
 x=df[(df["d"]==d)&(df["hm"]>=max("10:00",front_time))&(df["hm"]<="11:30")]
 if x.empty:return None
 x=x.copy();x["vwap"]=x["amount"].cumsum()/x["vol"].replace(0,float("nan")).cumsum()
 hit=x[x["close"]<=x["vwap"]*1.005]
 if hit.empty:return None
 return float(hit.iloc[0]["close"]),hit.iloc[0]["hm"]
trades=[]
for th in CFG["themes"]:
 ld=LD.get(th["name"],"19000101")
 cores=[x for x in th["cores"] if x["code"] in names]
 frames={c["code"]:load_frame(c["code"]) for c in cores}
 # theme prior5d return from core daily equal-weight
 rets=[]
 for d in MD:
  vals=[pct(c["code"],d) for c in cores if pct(c["code"],d) is not None]
  rets.append(sum(vals)/len(vals) if vals else 0)
 last=-999
 for i in range(25,len(MD)-1):
  d=MD[i]
  if d<ld:continue
  if sum(rets[i-5:i])>0.08:continue
  front=None;ftime=None
  for c in cores:
   if not mainboard(c["code"]):continue
   t=first_limit(frames,c["code"],d)
   if t and (ftime is None or t<ftime):front=c["code"];ftime=t
  if not front:continue
  if i-last<5:continue
  for role in ("中军","弹性","前排"):
   cand=[c["code"] for c in cores if c["role"]==role and c["code"]!=front]
   if not cand:continue
   code=max(cand,key=lambda c:max_amt(c,d))
   df=frames.get(code)
   if df is None:continue
   mb=minute_entry(df,d,ftime,code)
   if not mb:continue
   entry,etime=mb;nd=MD[i+1]
   try:exitp=M[nd][code]["open"]
   except Exception:continue
   r=exitp/entry-1-0.0037
   # control: 事件确认后的10:30分钟收盘买，次日开盘卖
   xc=df[(df["d"]==d)&(df["hm"]>="10:30")&(df["hm"]<="10:31")]
   ctrl=None
   if not xc.empty:
    cp=float(xc.iloc[0]["close"]);ctrl=exitp/cp-1-0.0037
   trades.append({"theme":th["name"],"date":d,"role":role,"front":names.get(front,front),"front_code":front,"front_time":ftime,"code":code,"name":names.get(code,""),"entry":entry,"entry_time":etime,"exit":exitp,"ret":r,"control":ctrl})
  last=i
def st(rows,key="ret"):
 rr=[x[key] for x in rows if x.get(key) is not None]
 if not rr:return {"n":0}
 return {"n":len(rr),"win":round(sum(1 for x in rr if x>0)/len(rr)*100,1),"mean":round(statistics.mean(rr)*100,2),"sum":round(sum(rr)*100,2)}
out={"events":len(set((x["theme"],x["date"]) for x in trades)),"trades":len(trades),"signal":st(trades),"control":st(trades,"control"),"by_theme":{},"by_role":{},"details":trades[:300]}
for t in sorted(set(x["theme"] for x in trades)):out["by_theme"][t]=st([x for x in trades if x["theme"]==t])
for r in sorted(set(x["role"] for x in trades)):out["by_role"][r]=st([x for x in trades if x["role"]==r])
(R/"research/theme_intraday/backtest_v2.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print(json.dumps({k:out[k] for k in ("events","trades","signal","control","by_role")},ensure_ascii=False,indent=1))
