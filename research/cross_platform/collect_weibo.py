# -*- coding: utf-8 -*-
"""微博搜索采集：高互动股票/短线相关帖子，存 artifacts/weibo_corpus。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"weibo_corpus";OUT.mkdir(exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
w=json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8"))
for c in w: S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["集合竞价 涨停","首板 涨停","龙头战法","情绪周期 短线","一进二 打板","弱转强 短线","连板 梯队","涨停回马枪","尾盘 买入 涨停","量价 选股","游资 心法","短线 复盘 涨停","退潮 冰点 短线","半路 打板","空间板 接力"]
seen={}
for q in queries:
 for page in range(1,4):
  try:
   u="https://m.weibo.cn/api/container/getIndex"
   j=S.get(u,params={"containerid":f"100103type=1&q={q}","page":page},timeout=20).json()
  except Exception: break
  cards=(j.get("data") or {}).get("cards") or []
  for c in cards:
   for mb in (c.get("card_group") or [c]):
    m=mb.get("mblog") or {}
    if not m: continue
    mid=str(m.get("id") or mb.get("id") or "")
    if not mid or mid in seen: continue
    text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=html.unescape(text);text=re.sub(r"\s+"," ",text).strip()
    if len(text)<30: continue
    seen[mid]={"type":"weibo","id":mid,"bid":m.get("bid"),"user":(m.get("user") or {}).get("screen_name"),
      "created":m.get("created_at"),"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,
      "attitudes":m.get("attitudes_count") or 0,"text":text,"url":"https://m.weibo.cn/detail/"+mid,"query":q}
  time.sleep(0.5)
print("candidates",len(seen),flush=True)
rows=sorted(seen.values(),key=lambda x:-(x["reposts"]*3+x["comments"]*2+x["attitudes"]))[:250]
for r in rows:
 (OUT/f"weibo_{r['id']}.json").write_text(json.dumps(r,ensure_ascii=False,indent=1),encoding="utf-8")
 (OUT/f"weibo_{r['id']}.txt").write_text(f"{r['user']} | {r['created']}\n{r['text']}\n",encoding="utf-8")
json.dump({"queries":queries,"candidates":len(seen),"saved":len(rows)},open(A/"weibo_corpus_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(rows),flush=True)
