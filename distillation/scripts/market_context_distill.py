# -*- coding: utf-8 -*-
"""视频×行情结合蒸馏：给每条视频对齐当日市场状态与未来1/3/5日结果，做条件统计。只读研究。"""
import json,pickle,collections,math
from pathlib import Path
from datetime import datetime,timezone,timedelta
import numpy as np
R=Path(__file__).resolve().parents[2];D=R/"distillation";OUT=D/"data/videos";C=timezone(timedelta(hours=8))
idx=pickle.load(open(R/"data/index/sse_daily.pkl","rb"));sent=pickle.load(open(R/"data/sentiment/series.pkl","rb"));lim=pickle.load(open(R/"data/limit/limit_list.pkl","rb"));limz=pickle.load(open(R/"data/limit/limit_list_z.pkl","rb"));limd=pickle.load(open(R/"data/limit/limit_list_d.pkl","rb"))
days=sorted(idx)
# 宽度用研究面板到2026-12-04；更晚日期用指数/涨停/情绪替代
try:
 p=__import__("research.concept_roles.rotation.common",fromlist=["panel"]).panel("20261204");pd={d:i for i,d in enumerate(p.days)};pdays=p.days
except Exception as e:
 p=None;pd={};pdays=[]
def breadth(day):
 if p is None or day not in pd:return None,None,None
 i=pd[day];v=p.valid[i];pc=p.pct_chg[i];ok=v&np.isfinite(pc)
 if not ok.any():return None,None,None
 return int((pc[ok]>0).sum()),int((pc[ok]<0).sum()),float(np.nansum(p.amount[i][ok]))
def ma(x,n):
 if len(x)<n:return None
 return float(np.mean(x[-n:]))
def ctx(day):
 i=days.index(day);x=idx[day];c=x.get("close");o=x.get("open")
 def ret(n):
  j=i-n
  if j<0 or not idx[days[j]].get("close") or not c:return None
  return (c/idx[days[j]]["close"]-1)*100
 vals=[idx[d].get("close") for d in days[max(0,i-60):i+1] if idx[d].get("close")];m7=ma(vals,7);m20=ma(vals,20);m56=ma(vals,56)
 reg="neutral"
 if m7 and m20 and m56:
  if m7>m20>m56:reg="bull"
  elif m7<m20<m56:reg="bear"
 lims=[r for r in lim.get(day,[]) if r.get("limit")=="U"];up=len(lims);down=len(limd.get(day,[]));broken=len(limz.get(day,[]))
 bup,bdn,amt=breadth(day)
 # outcomes
 nx=days[i+1] if i+1<len(days) else None
 r1=None;r3=None;r5=None
 if nx:
  y=idx[nx];r1=(y["close"]/y["open"]-1)*100 if y.get("open") and y.get("close") else None
 if i+3<len(days) and c:r3=(idx[days[i+3]]["close"]/c-1)*100
 if i+5<len(days) and c:r5=(idx[days[i+5]]["close"]/c-1)*100
 return dict(date=day,close=c,ret1=ret(1),ret3=ret(3),ret5=ret(5),ma7=m7,ma20=m20,ma56=m56,regime=reg,ret_regime=(c/m7-1)*100 if m7 and c else None,sent=sent.get(day),limit_up=up,limit_down=down,broken=broken,up=up if up else bup,down=down if down else bdn,amount=amt,next_open_close=r1,next3=r3,next5=r5)
# 预计算每日上下文
CTX={d:ctx(d) for d in days if "20200101"<=d<="20261214"}
STAGES=["冰点","退潮","分歧","高潮","修复","反弹"];ACTIONS=["低吸","不追","兑现","休息","降仓","控仓","进攻","加仓","减仓","跑路"]
THEMES=["AI","半导体","机器人","光模块","CPO","算力","芯片","消费","商业航天","锂电","华为","昇腾","DeepSeek","可控核聚变","量子","网络安全","券商","金融","医药","军工","稀土","固态电池","汽车","传媒","游戏","地产","旅游","内需","银行","白酒","黄金","有色"]
RULES=["5日线","中军","净额","缩量","放量","仓位","回撤","炸板","开板","背离","金叉","死叉","60分钟","日线","周线","缺口","支撑","压力","换手率","队长","护盘","降温","韭菜","国家队","财报","市盈率","ETF","美联储","过左峰","左峰","洗盘","试盘","汇金","连板","涨停","首板","龙虎榜","游资","机构"]
UPS={"3546929266952873":"擒龙先生","11430504":"来去由心","1593359860":"牛散赵哥","3706972811561025":"土豆看财报","471949556":"海螺复盘","3706966528494365":"_向阳阳阳阳","1124741569":"股林盟主_","625315686":"桃哥复盘-","95391373":"陈小群o","415328137":"财经导师大将之风","1730633213":"新晋作手"}
rows=[]
for uid,name in UPS.items():
 for fp in (OUT/uid).glob("*.json"):
  d=json.loads(fp.read_text(encoding="utf-8"));dt=datetime.fromtimestamp(d["pubdate"],C).strftime("%Y%m%d") if d.get("pubdate") else "";ct=CTX.get(dt)
  if not ct:continue
  txt=(d.get("title") or "")+" "+(d.get("transcript") or "")+" "+" ".join(x.get("text") or "" for x in (d.get("frames") or []))
  rows.append({"uid":uid,"up":name,"date":dt,"bvid":d["bvid"],"title":d.get("title"),"stages":[x for x in STAGES if x in txt],"actions":[x for x in ACTIONS if x in txt],"themes":[x for x in THEMES if x in txt],"rules":[x for x in RULES if x in txt],"ctx":ct})
# 市场状态分桶
def sb(c):
 s=c.get("sent")
 if s is None:return "sent_na"
 return "sent_low" if s<40 else ("sent_high" if s>=70 else "sent_mid")
def lb(c):
 u=c.get("limit_up") or 0
 return "lim_low" if u<50 else ("lim_high" if u>=80 else "lim_mid")
def rb(c):return c.get("regime","neutral")
for r in rows:r["bucket_sent"]=sb(r["ctx"]);r["bucket_lim"]=lb(r["ctx"]);r["bucket_reg"]=rb(r["ctx"])
def stats(xs):
 xs=[x for x in xs if x is not None]
 if not xs:return None
 return {"n":len(xs),"next":round(float(np.mean(xs)),3),"win":round(float(np.mean([x>0 for x in xs])*100),1),"med":round(float(np.median(xs)),3)}
out={"generated_at":"2026-12-15","videos":len(rows),"bysent":{},"bylim":{},"byreg":{},"labels":{},"buckets":{}}
# bucket baselines
for key,fn in [("bysent",sb),("bylim",lb),("byreg",rb)]:
 g=collections.defaultdict(list)
 for r in rows:g[fn(r["ctx"])].append(r)
 out[key]={k:{"videos":len(v),"next":stats([x["ctx"]["next_open_close"] for x in v]),"next3":stats([x["ctx"]["next3"] for x in v])} for k,v in g.items()}
# label/action conditional
for field,names in [("stage",STAGES),("action",ACTIONS),("rule",RULES)]:
 rec={}
 for lab in names:
  if field=="stage":sel=[r for r in rows if lab in r["stages"]]
  elif field=="action":sel=[r for r in rows if lab in r["actions"]]
  else:sel=[r for r in rows if lab in r["rules"]]
  if not sel:continue
  rec[lab]={"n":len(sel),"all":stats([x["ctx"]["next_open_close"] for x in sel]),"by_sent":{},"by_lim":{},"by_reg":{}}
  for buck,fn in [("by_sent",sb),("by_lim",lb),("by_reg",rb)]:
   for k in set(fn(x["ctx"]) for x in sel):
    sub=[x for x in sel if fn(x["ctx"])==k];rec[lab][buck][k]=stats([x["ctx"]["next_open_close"] for x in sub])
 out["labels"][field]=rec
(D/"analysis").mkdir(exist_ok=True);(D/"analysis/context_distill.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
# save daily context
(D/"analysis/context_daily.json").write_text(json.dumps(CTX,ensure_ascii=False,indent=1),encoding="utf-8")
print("videos",len(rows));print("buckets",{k:out[k] for k in ["bysent","bylim","byreg"]})
for f in ["stage","action"]:
 print("==",f)
 for k,v in out["labels"][f].items():print(k,v["n"],v["all"],"sent",v["by_sent"])
