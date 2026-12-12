# -*- coding: utf-8 -*-
"""从历史行情段提取各概念核心票，供后续行情复用（含角色）。"""
import json,pickle
from pathlib import Path
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
C=pickle.loads((R/"data/ths/concept_daily_585.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
def mainboard(c):
 c6=str(c)[:6]
 if str(names.get(c,"")).startswith(("ST","*ST","S*ST","SST","退市")):return False
 return c6.startswith(("600","601","603","605","000","001","002","003"))
def eps(dates,close,th=0.10,dd=0.07):
 out=[];mode=None;low=None;peak=None;ld=None
 for i,c in enumerate(close):
  d=dates[i]
  if mode is None:mode="down";low=c;ld=d;continue
  if mode=="down":
   if c<low:low=c;ld=d
   elif c>=low*(1+th):mode="up";peak=c;pd=d
  else:
   if c>peak:peak=c;pd=d
   elif c<=peak*(1-dd):out.append((ld,pd,peak/low-1));mode="down";low=c;ld=d
 if mode=="up":out.append((ld,pd,peak/low-1))
 return out
def stats(code,start,end):
 try:i0=MD.index(start);i1=MD.index(end)
 except ValueError:return None
 try:px0=M[start][code]["close"];px1=M[end][code]["close"]
 except Exception:return None
 if not px0 or not px1:return None
 g=px1/px0-1;limit=0;first=None;firstlim=None;peak=px1
 for d in MD[i0:i1+1]:
  try:c=M[d][code]["close"]
  except Exception:continue
  if not c:continue
  if c>peak:peak=c
  if first is None and c/px0-1>=0.10:first=d
  if firstlim is None:
   try:pc=M[MD[MD.index(d)-1]][code]["close"]
   except Exception:pc=None
   if pc and c/pc-1>=0.095:firstlim=d
  if d!="20261211" or True:pass
 # limit count
 for d in MD[i0:i1+1]:
  try:pc=M[MD[MD.index(d)-1]][code]["close"];c=M[d][code]["close"]
  except Exception:continue
  if pc and c/pc-1>=0.095:limit+=1
 amt=0;n=0
 for d in MD[max(0,i0-20):i0]:
  try:amt+=M[d][code].get("amount",0) or 0;n+=1
  except Exception:pass
 return {"code":code,"name":names.get(code,""),"gain":peak/px0-1,"first":first,"first_limit":firstlim,"limit_count":limit,"avg_amt":amt/n if n else 0}
rows=[]
for theme,x in C.items():
 mems=[c for c in TM.get(str(x.get("code")),[]) if c in names and mainboard(c)]
 if len(mems)<5:continue
 dates=x["dates"];close=x["close"]
 for start,end,g in eps(dates,close):
  if g<0.15 or start not in M or end not in M:continue
  ss=[]
  for c in mems:
   z=stats(c,start,end)
   if z:ss.append(z)
  if len(ss)<3:continue
  # 龙头：最早+10%且涨幅大；前排：最早涨停；中军：平均成交额最大；弹性：涨幅最大（非龙头/中军）
  early=[z for z in ss if z["first"]]
  leader=max(early or ss,key=lambda z:(z["gain"],-MD.index(z["first"] or end)))
  mids=max(ss,key=lambda z:z["avg_amt"])
  flex=max([z for z in ss if z["code"] not in (leader["code"],mids["code"])] or ss,key=lambda z:z["gain"])
  front=min([z for z in ss if z["first_limit"]] or ss,key=lambda z:MD.index(z["first_limit"] or end))
  core=[];seen=set()
  for role,z in [("龙头",leader),("中军",mids),("弹性",flex),("前排",front)]:
   if z["code"] in seen:continue
   seen.add(z["code"]);core.append({"role":role,**z})
  rows.append({"theme":theme,"start":start,"peak":end,"index_gain":g,"cores":core})
rows.sort(key=lambda x:(x["theme"],x["start"]))
(R/"research/theme_intraday/core_history.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print("episodes",len(rows),"themes",len(set(x["theme"] for x in rows)))
for x in rows[:8]:print(x["theme"],x["start"],x["peak"],round(x["index_gain"]*100,1),[(c["role"],c["name"]) for c in x["cores"]])
