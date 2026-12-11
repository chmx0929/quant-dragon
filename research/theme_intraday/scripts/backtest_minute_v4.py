# -*- coding: utf-8 -*-
"""V4：资金回流确认+多出口+市场过滤+训练/测试拆分。"""
import json,pickle,statistics,itertools
from pathlib import Path
import pandas as pd
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
CFG=json.loads((R/"research/theme_intraday/theme_config.json").read_text(encoding="utf-8"));AUC=pickle.loads((R/"data/auction/auction_o.pkl").read_bytes());SSE=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes())
TI=pickle.loads((R/"data/ths/ths_index.pkl").read_bytes());LD={}
for x in TI:LD.setdefault(x.get("name",""),x.get("list_date") or "19000101")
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
def first_limit(frames,code,d):
 df=frames.get(code)
 if df is None:return None
 try:i=MD.index(d)
 except ValueError:return None
 if i==0:return None
 try:pc=M[MD[i-1]][code]["close"]
 except Exception:return None
 x=df[(df["d"]==d)&(df["hm"]>="09:30")&(df["hm"]<="10:30")]
 if x.empty:return None
 hit=x[x["close"]/pc-1>=0.095]
 if hit.empty:return None
 return hit.iloc[0]["hm"]
def auction_gain(code,d):
 try:
  i=MD.index(d);pc=M[MD[i-1]][code]["close"];c=AUC[d][code]["c"];return c/pc-1
 except Exception:return None
def sse_ok(d,mode):
 if mode=="none":return True
 try:
  i=MD.index(d);prev=MD[i-1];closes=[SSE[x]["close"] for x in MD[max(0,i-20):i] if x in SSE]
  if not closes:return True
  if mode=="ma20":return SSE[prev]["close"]>sum(closes)/len(closes)
  if mode=="notdown":return SSE[prev]["close"]/SSE[MD[i-2]]["close"]-1>-0.015
 except Exception:return True
 return True
def entry(df,d,front_time,mode):
 x=df[(df["d"]==d)&(df["hm"]>=max("10:00",front_time))&(df["hm"]<="11:30")].copy()
 if x.empty:return None
 x["vwap"]=x["amount"].cumsum()/x["vol"].replace(0,float("nan")).cumsum()
 # 先找回踩VWAP
 touch=None
 for idx in x.index:
  if x.loc[idx,"close"]<=x.loc[idx,"vwap"]*1.005:touch=idx;break
 if touch is None:return None
 if mode=="touch":return float(x.loc[touch,"close"]),x.loc[touch,"hm"]
 # 确认：回踩后3分钟内收回VWAP，且价格高于回踩低点，下一分钟开盘买
 pos=x.index.get_loc(touch)
 for k in range(1,4):
  if pos+k>=len(x):break
  j=x.index[pos+k]
  if x.loc[j,"close"]>=x.loc[j,"vwap"]*1.005 and x.loc[j,"close"]>x.loc[touch,"close"]:
   if pos+k+1<len(x):
    jj=x.index[pos+k+1];return float(x.loc[jj,"open"]),x.loc[jj,"hm"]
   return float(x.loc[j,"close"]),x.loc[j,"hm"]
 return None
def ret_for(code,i,entryp,exitmode):
 try:
  if exitmode=="next_open":p=M[MD[i+1]][code]["open"]
  elif exitmode=="next_close":p=M[MD[i+1]][code]["close"]
  elif exitmode=="hold3":p=M[MD[i+3]][code]["close"]
  else:return None
  return p/entryp-1-0.0037
 except Exception:return None
# 预计算事件
events=[]
for th in CFG["themes"]:
 ld=LD.get(th["name"],"19000101");cores=[x for x in th["cores"] if x["code"] in names];frames={c["code"]:load_frame(c["code"]) for c in cores}
 rets=[]
 for d in MD:
  vals=[pct(c["code"],d) for c in cores if pct(c["code"],d) is not None];rets.append(sum(vals)/len(vals) if vals else 0)
 last=-999
 for i in range(30,len(MD)-1):
  d=MD[i]
  if d<ld:continue
  if sum(rets[i-5:i])>0.05 or sum(rets[i-10:i])>0.10:continue
  front=None;ftime=None
  for c in cores:
   if not mainboard(c["code"]):continue
   t=first_limit(frames,c["code"],d)
   if not t or t<"09:35":continue
   if ftime is None or t<ftime:front=c["code"];ftime=t
  if not front:continue
  ag=auction_gain(front,d)
  if ag is None or ag>0.03:continue
  if i-last<10:continue
  for role in ("中军","弹性"):
   cand=[c["code"] for c in cores if c["role"]==role and c["code"]!=front]
   if not cand:continue
   code=max(cand,key=lambda c:max_amt(c,d));df=frames.get(code)
   if df is None:continue
   for entrymode in ("touch","confirm"):
    mb=entry(df,d,ftime,entrymode)
    if not mb:continue
    entryp,etime=mb
    for exitmode in ("next_open","next_close","hold3"):
     r=ret_for(code,i,entryp,exitmode)
     if r is None:continue
     for market in ("none","ma20","notdown"):
      if not sse_ok(d,market):continue
      events.append({"theme":th["name"],"date":d,"role":role,"front":names.get(front,front),"front_time":ftime,"auction":round(ag*100,2),"code":code,"name":names.get(code,""),"entry":entryp,"entry_time":etime,"ret":r,"entrymode":entrymode,"exitmode":exitmode,"market":market})
  last=i
def st(rows):
 rr=[x["ret"] for x in rows]
 if not rr:return {"n":0}
 return {"n":len(rr),"win":round(sum(1 for x in rr if x>0)/len(rr)*100,1),"mean":round(statistics.mean(rr)*100,2),"sum":round(sum(rr)*100,2)}
out={"raw_events":len(events),"variants":{},"best":[]}
for entrymode,exitmode,market in itertools.product(("touch","confirm"),("next_open","next_close","hold3"),("none","ma20","notdown")):
 tr=[x for x in events if x["entrymode"]==entrymode and x["exitmode"]==exitmode and x["market"]==market]
 key=f"{entrymode}|{exitmode}|{market}";out["variants"][key]=st(tr)
# 训练/测试：按年
for key,v in out["variants"].items():
 tr=[x for x in events if f"{x['entrymode']}|{x['exitmode']}|{x['market']}"==key and x["date"]<="20241231"]
 te=[x for x in events if f"{x['entrymode']}|{x['exitmode']}|{x['market']}"==key and x["date"]>"20241231"]
 out["variants"][key]["train"]=st(tr);out["variants"][key]["test"]=st(te)
out["best"]=sorted([{"key":k,**v} for k,v in out["variants"].items()],key=lambda x:x.get("mean",-99),reverse=True)[:10]
(R/"research/theme_intraday/backtest_v4.json").write_text(json.dumps(out,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print(json.dumps({"raw":out["raw_events"],"best":out["best"][:5]},ensure_ascii=False,indent=1))
