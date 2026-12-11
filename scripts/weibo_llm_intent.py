# -*- coding: utf-8 -*-
"""LLM逐帖判定微博意图：只保留forward_buy前瞻推荐，排除持仓回顾/已赚/落袋/热门整理/连板/新闻。"""
import json,re,pickle,datetime,email.utils,requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import defaultdict
R=Path(r"E:/quant-dragon");K=R/"artifacts/weibo_kol";OUT=K/"overnight";now=datetime.datetime.now()
KEY=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json").read_text(encoding="utf-8",errors="ignore")).group(1)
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
  if d and start<=d<=now and r.get("mid"):rows.append(r)
# dedupe mid
uniq={}
for r in rows:uniq[str(r.get("mid"))]=r
rows=list(uniq.values())
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());code_full={};n2={}
for c,n in names.items():
 c6=str(c)[:6]
 if re.fullmatch(r"\d{6}",c6):
  code_full[c6]=str(c);nm=str(n).strip()
  if len(nm)>=3:n2[nm]=c6
def stock_codes(text,stocks):
 out=set()
 for s in stocks or []:
  s=str(s).strip()
  if s in n2:out.add(n2[s]);continue
  for nm,c in n2.items():
   if nm in s or s in nm:out.add(c);break
 for c in re.findall(r"(?<!\d)((?:00|30|60|68)\d{4})(?!\d)",text):
  if c in code_full:out.add(c)
 return out
def batch(items):
 lines=[]
 for i,(r) in enumerate(items,1):
  t=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")])[:700]
  lines.append(f"{i}. 博主={r.get('blogger','')} 内容={t}")
 prompt='''你是A股博主“下一交易日可执行推荐”分类器。只判断：博主是否明确建议读者未来买入/关注，而不是回顾已持仓、已赚多少、今日操作或热门整理。
只输出JSON对象：
{"results":[{"i":1,"intent":"forward_buy|past_holdings|sell|hot_recap|news|other","stocks":["原文明确被推荐买入的股票名"],"quote":"证据原文","horizon":"下一交易日/短线/其他"}]}
规则：
- 只有“建议买入/看好/可关注/低吸/上车/打板/目标价/明天重点”等面向未来的明确推荐 → forward_buy
- “我已持仓/已买入/已赚/浮盈/落袋/今日操作回顾/持仓更新/继续持有” → past_holdings（即使股票后来涨了，也不等于推荐读者买）
- 卖出/清仓/止盈 → sell
- 热门股整理/连板高标/龙虎榜/盘后数据/热度榜 → hot_recap
- 新闻公告复述 → news
- 其他 → other
关键：past_holdings 绝不能归为 forward_buy；stocks只填被明确建议未来买入的股票，不要把博主持仓或复盘中提到的股票算进去；不要编造。
下面是要分类的微博：
'''+"\n".join(lines)
 body={"model":"deepseek-chat","temperature":0,"response_format":{"type":"json_object"},"messages":[{"role":"user","content":prompt}]}
 for attempt in range(3):
  try:
   r=requests.post("https://api.deepseek.com/v1/chat/completions",headers={"Authorization":"Bearer "+KEY},json=body,timeout=90)
   if r.status_code==200:
    txt=r.json()["choices"][0]["message"]["content"];return items,json.loads(txt).get("results") or []
  except Exception:pass
 return items,[]
jobs=[rows[i:i+8] for i in range(0,len(rows),8)]
res=[]
with ThreadPoolExecutor(max_workers=4) as ex:
 for n,f in enumerate(as_completed([ex.submit(batch,j) for j in jobs]),1):
  items,out=f.result()
  for it in out:
   try:i=int(it.get("i"))-1
   except Exception:continue
   if 0<=i<len(items):
    r=dict(items[i]);r["llm_intent"]=it.get("intent");r["llm_stocks"]=it.get("stocks") or [];r["llm_quote"]=it.get("quote") or ""
    res.append(r)
  if n%20==0:print("llm",n,"/",len(jobs),flush=True)
# aggregate only forward_buy
groups=defaultdict(list)
for r in res:
 if r.get("llm_intent") != "forward_buy":continue
 text=" ".join([r.get("text",""),r.get("ocr",""),r.get("self_comment","")])
 for c in stock_codes(text,r.get("llm_stocks")):
  groups[c].append(r)
trusted={"价值投资日志","老艾观察"};watch={"顶级游资王","猪吃饲料z"}
picks=[]
for c,rs in groups.items():
 bs=[];evidence=[];urls=[];kinds=[]
 for r in rs:
  b=r.get("blogger") or "";uid=str(r.get("uid") or "");mid=str(r.get("mid") or "");u=f"https://weibo.com/{uid}/{mid}" if uid and mid else ""
  if b and b not in bs:bs.append(b)
  if u and u not in urls:urls.append(u)
  if u:evidence.append({"blogger":b,"url":u,"intent":r.get("llm_intent"),"quote":r.get("llm_quote","")})
  if r.get("llm_intent") not in kinds:kinds.append(r.get("llm_intent"))
 score=0;reasons=[]
 if "forward_buy" in kinds:reasons.append("LLM判定前瞻性明确推荐")
 if any(b in trusted for b in bs):score+=2;reasons.append("稳定白名单(历史前后半段通过)")
 if len(bs)>=2:score+=1;reasons.append("多博主提及")
 if any(b in watch for b in bs):reasons.append("实盘号")
 has_cost=any(k in " ".join(r.get("ocr","")+r.get("self_comment","") for r in rs) for k in ["成本","持仓","买入","卖出","清仓"])
 if has_cost:score+=1;reasons.append("图片/评论含持仓成本")
 picks.append({"code":code_full[c],"name":names.get(code_full[c],""),"n_bloggers":len(bs),"bloggers":bs,"score":score,"reason":"；".join(reasons),"urls":urls,"evidence":evidence,"sample":(rs[0].get("text") or rs[0].get("ocr") or "")[:160]})
picks.sort(key=lambda x:(-x["score"],-x["n_bloggers"],x["code"]))
data={"generated_at":now.isoformat(timespec="seconds"),"window_start":start.isoformat(timespec="seconds"),"records":len(rows),"llm_calls":len(jobs),"picks":picks[:30],"filter":"llm_intent_only;forward_buy"}
(K/"overnight_summary_llm.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
(R/"reports").mkdir(exist_ok=True);(R/"reports/weibo_overnight_summary_llm.json").write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 微博博主隔夜推荐（LLM逐帖意图）",f"- 窗口：{start:%m-%d %H:%M} ~ {now:%m-%d %H:%M}",f"- 原帖：{len(rows)}，LLM批次数：{len(jobs)}",""]
for x in picks[:20]:
 mark="A" if x["score"]>=3 else ("B" if x["score"]>=2 else "C")
 lines.append(f"- {mark} {x['name']}({x['code']}) 博主{x['n_bloggers']}人 {','.join(x['bloggers'][:4])}；{x['reason']}；{x['urls'][0] if x['urls'] else '无链接'}")
(K/"overnight_summary_llm.md").write_text("\n".join(lines),encoding="utf-8");(R/"reports/weibo_overnight_summary_llm.md").write_text("\n".join(lines),encoding="utf-8")
print("\n".join(lines))
