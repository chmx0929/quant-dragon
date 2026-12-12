# -*- coding: utf-8 -*-
"""旧文字提及初筛。导入即读取本地样本并写 analysis.json，t1 和 t2 为毛收益，不代表盘中台账方向准确率。"""
import json,re,pickle,email.utils
from pathlib import Path
from collections import defaultdict,Counter
import numpy as np
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";POSTS=K/"posts"
m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);di={d:i for i,d in enumerate(days)}
# 股票名/代码
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
code_full={};name_to_code={}
for code,name in names.items():
 c6=str(code)[:6]
 if not re.fullmatch(r"\d{6}",c6): continue
 code_full[c6]=code
 nm=str(name).strip()
 if len(nm)>=3 and not any(x in nm for x in ("退市",)):
  name_to_code.setdefault(nm,c6)
by_first=defaultdict(list)
for nm,c in name_to_code.items(): by_first[nm[0]].append((nm,c))
print("codes",len(code_full),"names",len(name_to_code),flush=True)
bull=["看好","推荐","关注","买入","低吸","打板","上车","布局","目标价","涨停","加仓","参与","重点","龙头","机会","牛股","强势","突破","反包","连板","首板","补涨","抄底","潜伏","干","梭哈"]
bear=["卖出","减仓","风险","回避","别买","出货","砸盘","止损","不碰","退潮","看空","利空","谨慎"]
code_re=re.compile(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)")
def mentions(text):
 out=set()
 for c6 in code_re.findall(text):
  if c6 in code_full: out.add(c6)
 for i,ch in enumerate(text):
  for nm,c in by_first.get(ch,[]):
   if text.startswith(nm,i): out.add(c)
 return out
def parse_dt(s):
 try: return email.utils.parsedate_to_datetime(s)
 except Exception: return None
def next_i(date):
 try: j=di.get(date)
 except: pass
 if j is None:
  for k,d in enumerate(days):
   if d>date: return k
  return None
 return j+1
rows=[];blog=Counter()
for p in POSTS.glob("*.json"):
 try: ps=json.loads(p.read_text(encoding="utf-8"))
 except: continue
 for x in ps:
  text=x.get("text") or "";dt=parse_dt(x.get("created_at") or "")
  if dt is None: continue
  date=dt.strftime("%Y%m%d")
  ms=mentions(text)
  if not ms: continue
  if not any(b in text for b in bull): continue
  for c6 in ms:
   rows.append({"date":date,"time":dt.strftime("%H:%M"),"code":c6,"full":code_full[c6],"name":names.get(code_full[c6],""),"uid":x.get("uid"),"blogger":x.get("name"),"text":text[:300],"mid":x.get("id")})
print("recommendation rows",len(rows),flush=True)
# forward returns
out=[]
cache={}
for r in rows:
 date=r["date"];i=next_i(date)
 if i is None or i+1>=len(days): continue
 c=r["full"]
 if c not in cache:
  cache[c]={
   "O":np.array([(m[d].get(c) or {}).get("open") or np.nan for d in days],float),
   "C":np.array([(m[d].get(c) or {}).get("close") or np.nan for d in days],float)}
 O=cache[c]["O"];C=cache[c]["C"]
 if not (np.isfinite(O[i]) and O[i]>0): continue
 # A股T+1：买入日不能卖；t1=次日开盘卖，t2=次日收盘卖
 t1=(O[i+1]/O[i]-1) if np.isfinite(O[i+1]) else np.nan
 t2=(C[i+1]/O[i]-1) if np.isfinite(C[i+1]) else np.nan
 if not np.isfinite(t1): continue
 r=dict(r);r.update({"entry_date":days[i],"t1":float(t1*100),"t2":float(t2*100) if np.isfinite(t2) else None})
 out.append(r)
print("evaluable",len(out),flush=True)
# consensus
by=defaultdict(list)
for r in out: by[(r["date"],r["code"])].append(r)
cons=[]
for (d,c),rs in by.items():
 authors={x["uid"] for x in rs};nameset={x["blogger"] for x in rs}
 t1=np.mean([x["t1"] for x in rs])
 cons.append({"date":d,"code":c,"name":rs[0]["name"],"n":len(authors),"bloggers":sorted(nameset),"t1":round(float(t1),2),"ret":rs[0]["t1"]})
cons.sort(key=lambda x:(x["date"],-x["n"]))
# blogger stats
bstats=[]
for uid in {r["uid"] for r in out}:
 rs=[r for r in out if r["uid"]==uid]
 if len(rs)<5: continue
 v=np.array([r["t1"] for r in rs])
 bstats.append({"uid":uid,"blogger":rs[0]["blogger"],"n":len(rs),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2)})
bstats.sort(key=lambda x:(-x["n"]))
allv=np.array([r["t1"] for r in out])
summary={"n":len(out),"win":round(float((allv>0).mean()*100),1),"mean":round(float(allv.mean()),2),"median":round(float(np.median(allv)),2)}
# consensus stats by n
cstats={}
for th in [1,2,3,4,5]:
 rs=[x for x in cons if x["n"]>=th]
 if rs:
  v=np.array([x["t1"] for x in rs]);cstats[str(th)]={"n":len(v),"win":round(float((v>0).mean()*100),1),"mean":round(float(v.mean()),2)}
# recent top
recent=cons[-30:]
(K/"analysis.json").write_text(json.dumps({"summary":summary,"bloggers":bstats,"consensus_stats":cstats,"recent_consensus":recent,"recommendations":out,"consensus":cons},ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps({"summary":summary,"bloggers":bstats[:10],"consensus_stats":cstats,"recent":recent[-10:]},ensure_ascii=False,indent=1)[:5000],flush=True)
