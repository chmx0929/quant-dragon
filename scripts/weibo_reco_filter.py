# -*- coding: utf-8 -*-
"""从隔夜微博原帖中只筛“博主明确推荐/实盘操作”，排除热门股整理/连板/龙虎榜数据。"""
import json,re,pickle,datetime,email.utils
from pathlib import Path
from collections import defaultdict
R=Path(r"E:/quant-dragon");K=R/"artifacts/weibo_kol";OUT=K/"overnight";now=datetime.datetime.now()
try:
 idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes());prev=max(d for d in idx if d<now.strftime("%Y%m%d"));start=datetime.datetime.strptime(prev,"%Y%m%d").replace(hour=15)
except Exception:start=now-datetime.timedelta(hours=15)
def pdt(r):
 try:return email.utils.parsedate_to_datetime(r.get("created") or "").astimezone().replace(tzinfo=None)
 except Exception:return None
rows=[]
for f in sorted(OUT.glob("*.jsonl"))[-2:]:
 for line in f.read_text(encoding="utf-8").splitlines():
  try:r=json.loads(line)
  except Exception:continue
  d=pdt(r)
  if d and start<=d<=now:rows.append(r)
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
rec_words=("推荐","看好","关注","买入","建仓","加仓","低吸","上车","布局","目标价","可买","重点","潜伏","介入","打板","半路","止损","止盈","持仓","成本","实盘")
trade_words=("买入","建仓","加仓","持仓","成本","卖出","清仓","减仓","实盘","止盈","止损")
recap_words=("龙虎榜","连板高标","涨停复盘","盘后数据","机构身影","净买入","涨幅榜","人气榜","换手率","热门股整理","热门股点评","梳理","整理","复盘数据","涨停家数")
personal_words=("我","本人","我的","实盘","账户","持仓","成本","买入","卖出","加仓","减仓","清仓")
trusted={"价值投资日志","老艾观察"};watch={"顶级游资王","猪吃饲料z"}
def positions(text,code):
 name=str(names.get(code_full.get(code,""),""));pos=[]
 if name:pos+=[m.start() for m in re.finditer(re.escape(name),text)]
 c6=str(code_full.get(code,""))[:6]
 if c6:pos+=[m.start() for m in re.finditer(r"(?<!\d)"+re.escape(c6)+r"(?!\d)",text)]
 return pos
def accept(r,code):
 text=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")]);ps=positions(text,code)
 if not ps:return None
 recap=any(k in text for k in recap_words);personal=any(k in text for k in personal_words)
 rec_near=any(any(k in text[max(0,p-60):p+90] for k in rec_words) for p in ps)
 trade_near=any(any(k in text[max(0,p-60):p+90] for k in trade_words) for p in ps)
 if not(rec_near or trade_near):return None
 if recap and not personal:return None
 return "推荐" if rec_near else "实盘操作"
groups=defaultdict(list)
for r in rows:
 text=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")])
 for c in mentions(text):
  k=accept(r,c)
  if k:groups[c].append((r,k))
res=[]
for c,items in groups.items():
 rs=[x[0] for x in items];kinds=[x[1] for x in items];bs=[];evidence=[];urls=[]
 for idx,r in enumerate(rs):
  b=r.get("blogger") or ""
  uid=str(r.get("uid") or "");mid=str(r.get("mid") or "")
  u=f"https://weibo.com/{uid}/{mid}" if uid and mid else (r.get("url") or "")
  if b and b not in bs:bs.append(b)
  if u and u not in urls:urls.append(u)
  if u:evidence.append({"blogger":b or "未知","url":u,"kind":kinds[idx] if idx<len(kinds) else ""})
 has_cost=any(k in " ".join(r.get("ocr","")+r.get("self_comment","") for r in rs) for k in ["成本","持仓","买入","卖出","清仓"])
 score=0;reasons=[]
 if "推荐" in kinds:reasons.append("博主明确推荐")
 if "实盘操作" in kinds:reasons.append("博主实盘操作/持仓")
 if any(b in trusted for b in bs):score+=2;reasons.append("稳定白名单(历史前后半段通过)")
 if len(bs)>=2:score+=1;reasons.append("多博主提及")
 if any(b in watch for b in bs):reasons.append("实盘号")
 if has_cost:score+=1;reasons.append("图片/评论含持仓成本")
 res.append({"code":code_full[c],"name":names.get(code_full[c],""),"n_bloggers":len(bs),"bloggers":bs,"score":score,"reason":"；".join(reasons),"urls":urls,"evidence":evidence,"sample":(rs[0].get("text") or rs[0].get("ocr") or "")[:160],"ocr":bool(rs[0].get("ocr")),"comments":bool(rs[0].get("self_comment"))})
res.sort(key=lambda x:(-x["score"],-x["n_bloggers"],x["code"]))
data={"generated_at":now.isoformat(timespec="seconds"),"window_start":start.isoformat(timespec="seconds"),"records":len(rows),"picks":res[:30],"filter":"recommend_or_trade_only;exclude_recap"}
(K/"overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
(R/"reports").mkdir(exist_ok=True);(R/"reports/weibo_overnight_summary.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 微博博主隔夜推荐（只含明确推荐/实盘操作）",f"- 窗口：{start:%m-%d %H:%M} ~ {now:%m-%d %H:%M}",f"- 原帖：{len(rows)}",""]
for x in res[:20]:
 mark="A" if x["score"]>=3 else ("B" if x["score"]>=2 else "C");link=x["urls"][0] if x["urls"] else "无链接"
 lines.append(f"- {mark} {x['name']}({x['code']}) 博主{x['n_bloggers']}人 {','.join(x['bloggers'][:4])}；{x['reason']}；{link}")
(K/"overnight_summary.md").write_text("\n".join(lines),encoding="utf-8");(R/"reports/weibo_overnight_summary.md").write_text("\n".join(lines),encoding="utf-8")
print("\n".join(lines))
