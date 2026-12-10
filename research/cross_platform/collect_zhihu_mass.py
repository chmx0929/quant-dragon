# -*- coding: utf-8 -*-
"""知乎大规模语料：搜索多关键词，抓正文；失败用excerpt。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/zhihu";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.zhihu.com/","Accept":"application/json"})
for c in json.loads((A/"zhihu_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
S.headers["x-xsrftoken"]=S.cookies.get("_xsrf") or ""
queries=["龙头战法","情绪周期","集合竞价","一进二","首板 涨停","倍量","量价关系","涨停回踩","低吸战法","短线复盘","游资心法","交易系统","涨停 回马枪","弱转强","分歧 转一致","连板 梯队","竞价 弱转强","尾盘 买入","半路 打板","情绪 冰点","空间板","妖股 战法","退潮期","卡位 补涨","分时 承接","量比 选股","龙头 首阴","断板 反包","炸板 反包","首阴 反包","核按钮 低吸","地天板","打板 纪律","仓位 管理","止损 纪律","主线 题材","板块 轮动","复盘 方法","趋势 交易","均线 战法"]
items={}
for q in queries:
 for page in range(3):
  try:
   j=S.get("https://www.zhihu.com/api/v4/search_v3",params={"t":"general","q":q,"correction":1,"offset":page*20,"limit":20},timeout=10).json()
  except Exception: break
  for x in j.get("data") or []:
   o=x.get("object") or {}; typ=o.get("type")
   if typ not in ("answer","article"): continue
   oid=o.get("id"); qq=o.get("question") if isinstance(o.get("question"),dict) else {}
   key=f"{typ}_{oid}"
   items.setdefault(key,{"platform":"zhihu","type":typ,"id":oid,"question":qq.get("title") or "", "title":o.get("title") or "", "excerpt":o.get("excerpt") or "", "votes":o.get("voteup_count") or 0,"query":q})
  time.sleep(0.20)
 print("search",len(items),flush=True)
# fetch top 900 by votes
cand=sorted(items.values(),key=lambda x:-(x.get("votes") or 0))[:900]
ok=0;ex=0;fail=0
for n,it in enumerate(cand,1):
 try:
  if it["type"]=="answer":
   u=f"https://www.zhihu.com/api/v4/answers/{it['id']}";params={"include":"content,voteup_count,created_time,author,question"}
  else:
   u=f"https://www.zhihu.com/api/v4/articles/{it['id']}";params={"include":"content,voteup_count,created_time,author"}
  r=S.get(u,params=params,timeout=10);j=r.json()
  if r.status_code!=200 or j.get("error"): raise ValueError("bad")
  content=re.sub(r"<[^>]+>","\n",j.get("content") or "");content=html.unescape(content);content=re.sub(r"\n{3,}","\n\n",content).strip()
  if len(content)<120:
   content=str(it.get("excerpt") or "")
  if len(content)<80:
   fail+=1; time.sleep(0.15); continue
  meta={"platform":"zhihu","type":it["type"],"id":it["id"],"question":it.get("question") or ((j.get("question") or {}).get("title") if isinstance(j.get("question"),dict) else ""),"title":j.get("title") or it.get("title") or "","author":(j.get("author") or {}).get("name"),"created":j.get("created_time"),"votes":j.get("voteup_count") or it.get("votes"),"query":it.get("query"),"url":j.get("url") or ""}
  (OUT/f"zhihu_{it['type']}_{it['id']}.json").write_text(json.dumps({"meta":meta,"content":content},ensure_ascii=False,indent=1),encoding="utf-8")
  ok+=1
 except Exception:
  fail+=1; time.sleep(0.15)
 time.sleep(0.18)
 if n%100==0: print("fetch",n,"ok",ok,"fail",fail,flush=True)
json.dump({"platform":"zhihu","queries":len(queries),"candidates":len(items),"saved":ok,"fail":fail},open(A/"cross_platform_corpus/zhihu_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",ok,fail,flush=True)
