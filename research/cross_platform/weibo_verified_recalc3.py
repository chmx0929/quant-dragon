# -*- coding: utf-8 -*-
"""扩词：实盘/持仓/成本/清仓等自选帖，重算认证博主。"""
import json,re,pickle,email.utils,numpy as np
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";data=[b for b in json.loads((K/"verified_active.json").read_text(encoding="utf-8")) if b.get("active")]
P=K/"verified_posts";allposts=[]
for b in data:
 p=P/f"{b['uid']}.json";posts=json.loads(p.read_text(encoding="utf-8")) if p.exists() else (b.get("posts") or [])
 for x in posts:x["uid"]=b["uid"];x["blogger"]=b["name"]
 allposts+=posts
media=("证券报","证券网","时报","日报","晚报","商报","财经网","新浪","凤凰","东方财富","全景","周刊","杂志","基金","资讯","证券","经济报道","新闻","央视","新华","每经","第一财经","界面","传媒","智库","研究所","卫视","网站","网","金融界","福布斯","网易","财经","社","视频","官方")
for x in allposts:x["personal"]=not any(k in x["blogger"] for k in media)
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());code_full={};n2={}
for code,name in names.items():
 c6=str(code)[:6]
 if not re.fullmatch(r"\d{6}",c6):continue
 code_full[c6]=code;nm=str(name).strip()
 if len(nm)>=3:n2.setdefault(nm,c6)
by=defaultdict(list)
for nm,c in n2.items():by[nm[0]].append((nm,c))
buy=("看好","推荐","关注","买入","低吸","打板","上车","布局","目标价","涨停","加仓","参与","重点","龙头","机会","牛股","强势","突破","反包","连板","首板","补涨","抄底","潜伏","实盘","持仓","建仓","自选","成本")
sell=("卖出","清仓","减仓","止盈","止损","跑路","出局","落袋")
code_re=re.compile(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)")
def mentions(text):
 out=set()
 for c6 in code_re.findall(text):
  if c6 in code_full:out.add(c6)
 for i,ch in enumerate(text):
  for nm,c in by.get(ch,[]):
   if text.startswith(nm,i):out.add(c)
 return out
def pdt(s):
 try:return email.utils.parsedate_to_datetime(s)
 except:return None
def next_i(date):
 if date in di:return di[date]+1
 for i,d in enumerate(days):
  if d>date:return i
 return None
recs=[]
for x in allposts:
 dt=pdt(x.get("created_at") or "")
 if not dt:continue
 d=dt.strftime("%Y%m%d")
 if d<"20261001":continue
 t=x.get("text") or ""
 direction="buy" if any(k in t for k in buy) else ("sell" if any(k in t for k in sell) else "")
 if not direction:continue
 for c6 in mentions(t):recs.append({"date":d,"uid":x["uid"],"blogger":x["blogger"],"personal":x["personal"],"code":c6,"full":code_full[c6],"name":names.get(code_full[c6],""),"direction":direction,"text":t[:200]})
seen=set();rr=[]
for r in recs:
 k=(r["uid"],r["date"],r["code"],r["direction"])
 if k not in seen:seen.add(k);rr.append(r)
out=[]
for r in rr:
 if r["direction"]!="buy":continue
 i=next_i(r["date"])
 if i is None or i+1>=len(days):continue
 O=np.array([(m[d].get(r["full"]) or {}).get("open") or np.nan for d in days],float)
 if not(np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1])):continue
 r=dict(r);r["t1"]=float((O[i+1]/O[i]-1)*100-0.36908);r["entry_date"]=days[i];out.append(r)
def st(rs):
 if not rs:return {"n":0}
 v=np.array([x["t1"] for x in rs]);return {"n":len(v),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2)}
print("mentions",len(recs),"dedup",len(rr),"buy_eval",len(out),"sell",sum(1 for r in rr if r["direction"]=="sell"),flush=True)
print("ALL",st(out));print("PERSONAL",st([x for x in out if x["personal"]]));print("MEDIA",st([x for x in out if not x["personal"]]))
# top bloggers
blog=[]
for uid in {x["uid"] for x in out}:
 rs=[x for x in out if x["uid"]==uid]
 if len(rs)<5:continue
 s=st(rs);s.update(blogger=rs[0]["blogger"],personal=rs[0]["personal"]);blog.append(s)
blog.sort(key=lambda x:(-x["n"]));print("TOP");[print(x) for x in blog[:10]]
# consensus and portfolio
byc=defaultdict(list)
for r in out:byc[(r["date"],r["code"])].append(r)
for th in [1,2,3]:
 rs=[(len({x["uid"] for x in v}),np.mean([x["t1"] for x in v])) for v in byc.values() if len({x["uid"] for x in v})>=th]
 if rs:
  v=np.array([y for _,y in rs]);print("CONS",th,"n",len(v),"win",round(float((v>0).mean()*100),1),"mean",round(float(v.mean()),2))
byp=defaultdict(dict)
for r in out:
 if r["personal"]:byp[r["entry_date"]].setdefault(r["code"],[]).append(r)
drs=[]
for d in days:
 if d not in byp:continue
 vals=[np.mean([x["t1"] for x in rs]) for rs in byp[d].values()]
 if vals:drs.append(float(np.mean(vals)))
v=np.array(drs);eq=1;peak=1;mdd=0
for x in drs:eq*=1+x/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
print("PORTFOLIO",len(v),round((eq-1)*100,2),round(mdd*100,2))
(K/"verified_recalc3.json").write_text(json.dumps({"mentions":len(recs),"dedup":len(rr),"buy_eval":len(out),"all":st(out),"personal":st([x for x in out if x["personal"]]),"media":st([x for x in out if not x["personal"]]),"bloggers":blog,"portfolio":{"days":len(v),"cum":round((eq-1)*100,2),"mdd":round(mdd*100,2)}},ensure_ascii=False,indent=1),encoding="utf-8")
