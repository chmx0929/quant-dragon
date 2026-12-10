# -*- coding: utf-8 -*-
"""次日08:00 汇总：17:00-08:00 博主选股/持仓/靠谱度。

输出：
- artifacts/weibo_kol/overnight_summary.{md,json}
- reports/weibo_overnight_summary.{md,json}（供08:00定时任务读取）
"""
import json,re,pickle,datetime
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";OUT=K/"overnight"
now=datetime.datetime.now();start=now-datetime.timedelta(hours=15)
files=sorted(OUT.glob("*.jsonl"))[-2:]
rows=[]
for f in files:
 for line in f.read_text(encoding="utf-8").splitlines():
  try:r=json.loads(line)
  except:continue
  rows.append(r)


# merge Chrome feed
try:
 cf=json.loads((K/"chrome_feed.json").read_text(encoding="utf-8"))
 for p in cf:
  rows.append({"ts":now.isoformat(timespec="seconds"),"created":p.get("ts"),"uid":p.get("uid"),"blogger":p.get("author"),"verified_reason":"","text":p.get("text") or "","ocr":"","self_comment":"","pics":p.get("pics") or []})
except Exception:pass

# merge topic/超话 feed
try:
 tf=json.loads((K/"topic_feed.json").read_text(encoding="utf-8"))
 for p in tf.get("posts") or []:
  rows.append({"ts":now.isoformat(timespec="seconds"),"created":p.get("created"),"uid":p.get("uid"),"blogger":p.get("name"),"verified_reason":"","text":p.get("text") or "","ocr":"","self_comment":"","pics":p.get("pics") or []})
except Exception:pass

# only recent window
def pdt(s):
 try:return datetime.datetime.strptime(s,"%Y-%m-%dT%H:%M:%S")
 except:return None
rows=[r for r in rows if pdt(r.get("ts")) and pdt(r["ts"])>=start]
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());code_full={};n2={}
for c,n in names.items():
 c6=str(c)[:6]
 if re.fullmatch(r"\d{6}",c6):
  code_full[c6]=str(c);nm=str(n).strip()
  if len(nm)>=3:n2[nm]=c6
by=defaultdict(list)
for nm,c in n2.items():by[nm[0]].append((nm,c))
def mentions(t):
 out=set()
 for c in re.findall(r"(?<!\d)(?:00|30|60|68)\d{4}(?!\d)",t):
  if c in code_full:out.add(c)
 for i,ch in enumerate(t):
  for nm,c in by.get(ch,[]):
   if t.startswith(nm,i):out.add(c)
 return out
trusted={"价值投资日志","老艾观察"}
watch={"顶级游资王","猪吃饲料z"}
groups=defaultdict(list)
for r in rows:
 text=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")])
 for c in mentions(text):
  groups[c].append(r)
res=[]
for c,rs in groups.items():
 bs=[]
 for r in rs:
  if r["blogger"] not in bs:bs.append(r["blogger"])
 score=0
 if any(b in trusted for b in bs):score+=2
 if len(bs)>=2:score+=1
 if any(k in " ".join(r.get("ocr","")+r.get("self_comment","") for r in rs) for k in ["成本","持仓","买入","卖出","清仓"]):score+=1
 res.append({"code":code_full[c],"name":names.get(code_full[c],""),"n_bloggers":len(bs),"bloggers":bs,"score":score,"sample":(rs[0].get("text") or rs[0].get("ocr") or "")[:160],"ocr":bool(rs[0].get("ocr")),"comments":bool(rs[0].get("self_comment"))})
res.sort(key=lambda x:(-x["score"],-x["n_bloggers"],x["code"]))
data={"generated_at":now.isoformat(timespec="seconds"),"window_start":start.isoformat(timespec="seconds"),"records":len(rows),"picks":res[:30]}
(K/"overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 微博博主隔夜选股汇总",f"- 窗口：{start:%m-%d %H:%M} ~ {now:%m-%d %H:%M}",f"- 帖子：{len(rows)}",""]
for x in res[:15]:
 mark="A" if x["score"]>=3 else ("B" if x["score"]>=2 else "C")
 lines.append(f"- {mark} {x['name']}({x['code']}) 博主{x['n_bloggers']}人 {','.join(x['bloggers'][:4])}")
(K/"overnight_summary.md").write_text("\n".join(lines),encoding="utf-8")
(R/"reports").mkdir(exist_ok=True)
(R/"reports/weibo_overnight_summary.md").write_text("\n".join(lines),encoding="utf-8")
(R/"reports/weibo_overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
print("\n".join(lines))
