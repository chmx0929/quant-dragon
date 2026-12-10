# -*- coding: utf-8 -*-
"""次日08:00 汇总：上一交易日15:00至当日08:00发布的微博（按帖子created_at过滤，不按抓取时间）。
输出：
- artifacts/weibo_kol/overnight_summary.{md,json}
- reports/weibo_overnight_summary.{md,json}（08:00定时任务读取）
"""
import json,re,pickle,datetime
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";OUT=K/"overnight"
now=datetime.datetime.now()
try:
 import pickle as _p
 _idx=_p.loads((R/"data/index/sse_daily.pkl").read_bytes())
 _today=now.strftime("%Y%m%d")
 _prev=max(d for d in _idx if d<_today)
 start=datetime.datetime.strptime(_prev,"%Y%m%d").replace(hour=15,minute=0,second=0)
except Exception:
 start=now-datetime.timedelta(hours=15)
rows=[]
for f in sorted(OUT.glob("*.jsonl"))[-2:]:
 for line in f.read_text(encoding="utf-8").splitlines():
  try:rows.append(json.loads(line))
  except Exception:pass
# Chrome feed
try:
 for p in json.loads((K/"chrome_feed.json").read_text(encoding="utf-8")):
  rows.append({"ts":now.isoformat(timespec="seconds"),"created":p.get("ts"),"uid":p.get("uid"),"blogger":p.get("author"),"verified_reason":"","text":p.get("text") or "","ocr":"","self_comment":"","pics":p.get("pics") or [],"url":p.get("url") or ""})
except Exception:pass
# topic feed
try:
 for p in (json.loads((K/"topic_feed.json").read_text(encoding="utf-8")).get("posts") or []):
  rows.append({"ts":now.isoformat(timespec="seconds"),"created":p.get("created"),"uid":p.get("uid"),"blogger":p.get("name"),"verified_reason":"","text":p.get("text") or "","ocr":"","self_comment":"","pics":p.get("pics") or [],"mid":p.get("mid")})
except Exception:pass
def pdt(s):
 try:return datetime.datetime.strptime(s,"%Y-%m-%dT%H:%M:%S")
 except Exception:return None
def post_dt(r):
 s=r.get("created") or ""
 try:
  import email.utils
  d=email.utils.parsedate_to_datetime(s)
  return d.astimezone().replace(tzinfo=None)
 except Exception:return None
rows=[r for r in rows if post_dt(r) and start<=post_dt(r)<=now]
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
trusted={"价值投资日志","老艾观察"};watch={"顶级游资王","猪吃饲料z"}
groups=defaultdict(list)
for r in rows:
 text=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")])
 for c in mentions(text):groups[c].append(r)
res=[]
for c,rs in groups.items():
 bs=[]
 for r in rs:
  b=r.get("blogger") or ""
  if b and b not in bs:bs.append(b)
 urls=[]
 for r in rs:
  uid=str(r.get("uid") or "");mid=str(r.get("mid") or "")
  u=f"https://weibo.com/{uid}/{mid}" if uid and mid else (r.get("url") or "")
  if u and u not in urls:urls.append(u)
 has_cost=any(k in " ".join(r.get("ocr","")+r.get("self_comment","") for r in rs) for k in ["成本","持仓","买入","卖出","清仓"])
 score=0
 reasons=[]
 if any(b in trusted for b in bs):score+=2;reasons.append("稳定白名单(历史前后半段通过)")
 if len(bs)>=2:score+=1;reasons.append("多博主提及")
 if any(b in watch for b in bs):reasons.append("实盘号")
 if has_cost:score+=1;reasons.append("图片/评论含持仓成本")
 if not reasons:reasons.append("单一博主，仅观察")
 res.append({"code":code_full[c],"name":names.get(code_full[c],""),"n_bloggers":len(bs),"bloggers":bs,"score":score,"reason":"；".join(reasons),"urls":urls[:3],"sample":(rs[0].get("text") or rs[0].get("ocr") or "")[:160],"ocr":bool(rs[0].get("ocr")),"comments":bool(rs[0].get("self_comment"))})
res.sort(key=lambda x:(-x["score"],-x["n_bloggers"],x["code"]))
data={"generated_at":now.isoformat(timespec="seconds"),"window_start":start.isoformat(timespec="seconds"),"records":len(rows),"picks":res[:30]}
(K/"overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 微博博主隔夜选股汇总",f"- 窗口：上一交易日15:00 ~ {now:%m-%d %H:%M}",f"- 帖子：{len(rows)}",""]
for x in res[:20]:
 mark="A" if x["score"]>=3 else ("B" if x["score"]>=2 else "C")
 link=x["urls"][0] if x["urls"] else "无链接"
 lines.append(f"- {mark} {x['name']}({x['code']}) 博主{x['n_bloggers']}人 {','.join(x['bloggers'][:4])}；{x['reason']}；{link}")
(K/"overnight_summary.md").write_text("\n".join(lines),encoding="utf-8")
(R/"reports").mkdir(exist_ok=True)
(R/"reports/weibo_overnight_summary.md").write_text("\n".join(lines),encoding="utf-8")
(R/"reports/weibo_overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
print("\n".join(lines))
