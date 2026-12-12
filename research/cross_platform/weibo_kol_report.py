# -*- coding: utf-8 -*-
"""旧版微博关键词与股票提及统计。导入即改写 analysis2.json，改变 MA20 历史试验样本。
rows 为原始提及记录，旧 t1_net 按固定百分点扣费。现行方向账本不读取这里的博主排名。"""
import json,re,pickle,email.utils,os
from pathlib import Path
from collections import defaultdict,Counter
import numpy as np
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";POSTS=K/(os.environ.get("KOL_POSTS") or "posts")
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
code_full={};name_to_code={}
for code,name in names.items():
 c6=str(code)[:6]
 if not re.fullmatch(r"\d{6}",c6): continue
 code_full[c6]=code;nm=str(name).strip()
 if len(nm)>=3: name_to_code.setdefault(nm,c6)
by_first=defaultdict(list)
for nm,c in name_to_code.items(): by_first[nm[0]].append((nm,c))
bull=["看好","推荐","关注","买入","低吸","打板","上车","布局","目标价","涨停","加仓","参与","重点","龙头","机会","牛股","强势","突破","反包","连板","首板","补涨","抄底","潜伏","梭哈","干"]
code_re=re.compile(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)")
media=("证券报","证券网","时报","财经网","新浪","凤凰","东方财富","全景","周刊","杂志","基金","股票","资讯","证券","经济报道","日报","晚报","新闻","央视","新华","每经","第一财经","界面","传媒","智库","研究所","卫视","网站","网","金融界","福布斯","网易","财经","社")
def mentions(text):
 out=set()
 for c6 in code_re.findall(text):
  if c6 in code_full: out.add(c6)
 for i,ch in enumerate(text):
  for nm,c in by_first.get(ch,[]):
   if text.startswith(nm,i): out.add(c)
 return out
def pdt(s):
 try:return email.utils.parsedate_to_datetime(s)
 except:return None
def next_idx(date):
 if date in di:return di[date]+1
 for i,d in enumerate(days):
  if d>date:return i
 return None
rows=[]
for p in POSTS.glob("*.json"):
 for x in json.loads(p.read_text(encoding="utf-8")):
  dt=pdt(x.get("created_at") or "")
  if not dt:continue
  text=x.get("text") or ""
  if not any(b in text for b in bull):continue
  ms=mentions(text)
  if not ms:continue
  for c6 in ms:
   rows.append({"date":dt.strftime("%Y%m%d"),"time":dt.strftime("%H:%M"),"code":c6,"full":code_full[c6],"name":names.get(code_full[c6],""),"uid":x.get("uid"),"blogger":x.get("name"),"text":text[:350],"mid":x.get("id"),"personal":not any(k in str(x.get("name")) for k in media)})
# daily consensus all
by=defaultdict(set)
for r in rows: by[(r["date"],r["code"])].add(r["uid"])
daily=[]
for (d,c),us in by.items():
 rs=[r for r in rows if r["date"]==d and r["code"]==c]
 daily.append({"date":d,"code":c,"name":rs[0]["name"],"n":len(us),"bloggers":sorted({r["blogger"] for r in rs})})
daily.sort(key=lambda x:(x["date"],-x["n"]))
# forward
out=[]
for r in rows:
 i=next_idx(r["date"])
 if i is None or i+1>=len(days):continue
 c=r["full"];O=np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float);C=np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)
 if not(np.isfinite(O[i]) and O[i]>0 and np.isfinite(O[i+1])):continue
 r=dict(r);r.update({"entry_date":days[i],"t1":float((O[i+1]/O[i]-1)*100),"t1_net":float((O[i+1]/O[i]-1)*100)-0.36908,"t2":float((C[i+1]/O[i]-1)*100) if np.isfinite(C[i+1]) else None});out.append(r)
def st(rs):
 if not rs:return {"n":0}
 v=np.array([x["t1"] for x in rs]);vn=np.array([x["t1_net"] for x in rs]);return {"n":len(v),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"mean_net":round(float(vn.mean()),2),"win_net":round(float((vn>0).mean()*100),1)}
blog=[]
for uid in {r["uid"] for r in out}:
 rs=[r for r in out if r["uid"]==uid]
 if len(rs)<8:continue
 s=st(rs);s.update({"uid":uid,"blogger":rs[0]["blogger"],"personal":rs[0]["personal"]});blog.append(s)
blog.sort(key=lambda x:(-x["n"]))
# consensus evaluable
byc=defaultdict(list)
for r in out: byc[(r["date"],r["code"])].append(r)
cons=[]
for (d,c),rs in byc.items():
 v=np.array([x["t1"] for x in rs]);cons.append({"date":d,"code":c,"name":rs[0]["name"],"n":len({x["uid"] for x in rs}),"t1":round(float(v.mean()),2),"bloggers":sorted({x["blogger"] for x in rs})})
cstat={}
for th in [1,2,3,4]:
 rs=[x for x in cons if x["n"]>=th]
 if rs:
  v=np.array([x["t1"] for x in rs]);cstat[str(th)]={"n":len(v),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2)}
allst=st(out)
personal=[x for x in out if x["personal"]];media_rows=[x for x in out if not x["personal"]]
pers=defaultdict(set)
for r in rows:
 if r["personal"]: pers[(r["date"],r["code"])].add(r["uid"])
daily_personal=[]
for (d,c),us in pers.items():
 rs=[r for r in rows if r["date"]==d and r["code"]==c and r["personal"]]
 daily_personal.append({"date":d,"code":c,"name":rs[0]["name"],"n":len(us),"bloggers":sorted({r["blogger"] for r in rs})})
payload={"n_recs":len(rows),"n_eval":len(out),"rows":rows,"all":allst,"personal":st(personal),"media":st(media_rows),"bloggers":blog,"consensus_stats":cstat,"daily_recent":daily[-30:],"daily_top":sorted(daily,key=lambda x:-x["n"])[:30],"daily_personal":sorted(daily_personal,key=lambda x:(x["date"],-x["n"]))[-30:],"recent_dates":sorted({x["date"] for x in rows})[-8:]}
(K/"analysis2.json").write_text(json.dumps(payload,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps({k:payload[k] for k in ["n_recs","n_eval","all","personal","media","consensus_stats","recent_dates"]},ensure_ascii=False,indent=1))
print("TOP BLOGGERS")
for b in blog[:15]:print(b)
print("DAILY TOP")
for x in payload["daily_top"][:20]:print(x)
