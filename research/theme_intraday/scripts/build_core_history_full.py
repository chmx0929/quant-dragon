# -*- coding: utf-8 -*-
"""全量THS日线核心票历史（Tushare补齐）。"""
import json,pickle
from pathlib import Path
R=Path(r"E:/quant-dragon");M=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());MD=sorted(M);names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
D=pickle.loads((R/"data/ths/ths_daily_full.pkl").read_bytes());TM=pickle.loads((R/"data/ths/ths_member.pkl").read_bytes())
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
def stat(code,s,e):
 try:i0=MD.index(s);i1=MD.index(e);p0=M[s][code]["close"];p1=M[e][code]["close"]
 except Exception:return None
 if not p0 or not p1:return None
 peak=p1;first=None;firstlim=None;lim=0
 for j in range(i0,i1+1):
  d=MD[j]
  try:c=M[d][code]["close"]
  except Exception:continue
  if c>peak:peak=c
  if first is None and c/p0-1>=0.10:first=d
  try:pc=M[MD[j-1]][code]["close"]
  except Exception:pc=None
  if pc and c/pc-1>=0.095:lim+=1
  if firstlim is None and pc and c/pc-1>=0.095:firstlim=d
 amt=[];n=0
 for d in MD[max(0,i0-20):i0]:
  try:amt.append(M[d][code].get("amount",0) or 0);n+=1
  except Exception:pass
 return {"code":code,"name":names.get(code,""),"gain":peak/p0-1,"first":first,"first_limit":firstlim,"limit_count":lim,"avg_amt":sum(amt)/len(amt) if amt else 0}
rows=[]
for code,x in D.items():
 mems=[c for c in TM.get(code,[]) if c in names and mainboard(c)]
 if len(mems)<5:continue
 dates=x["dates"];cl=x["close"]
 for s,e,g in eps(dates,cl):
  if g<0.15 or s not in M or e not in M:continue
  try:
   _i0=MD.index(s);_i1=MD.index(e)
  except ValueError:continue
  if _i1-_i0+1<3:continue
  ss=[z for z in (stat(c,s,e) for c in mems) if z]
  if len(ss)<3:continue
  early=[z for z in ss if z["first"]]
  leader=max(early or ss,key=lambda z:(z["gain"],-MD.index(z["first"] or e)))
  mids=max(ss,key=lambda z:z["avg_amt"])
  flex=max([z for z in ss if z["code"] not in (leader["code"],mids["code"])] or ss,key=lambda z:z["gain"])
  front=min([z for z in ss if z["first_limit"]] or ss,key=lambda z:MD.index(z["first_limit"] or e))
  core=[];seen=set()
  for role,z in [("龙头",leader),("中军",mids),("弹性",flex),("前排",front)]:
   if z["code"] in seen:continue
   seen.add(z["code"]);core.append({"role":role,**z})
  rows.append({"theme":x.get("name") or code,"code":code,"start":s,"peak":e,"index_gain":g,"cores":core})
rows.sort(key=lambda x:(x["theme"],x["start"]))
(R/"research/theme_intraday/core_history_full.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1,default=str),encoding="utf-8")
print("episodes",len(rows),"themes",len(set(x["theme"] for x in rows)))
