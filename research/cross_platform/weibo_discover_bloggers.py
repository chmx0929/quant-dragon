# -*- coding: utf-8 -*-
"""发现微博财经/股市博主。"""
import requests,json,time,re
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"weibo_kol";OUT.mkdir(exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["股市","股票","A股","短线","游资","涨停","龙头","打板","低吸","复盘","财经","投资","证券","基金","题材","情绪周期","连板","首板","量化","交易","炒股","实盘","财经博主","股市分析","大盘"]
seen={}
for q in queries:
 for page in range(1,6):
  try:
   j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"100103type=3&q={q}","page":page},timeout=15).json()
  except Exception: break
  cards=(j.get("data") or {}).get("cards") or []
  if not cards: break
  for c in cards:
   for g in c.get("card_group") or []:
    if g.get("card_type")!=10: continue
    u=g.get("user") or {};uid=str(u.get("id") or "")
    if not uid or uid in seen: continue
    name=u.get("screen_name") or "";desc=u.get("description") or g.get("desc1") or ""
    fans=str(u.get("followers_count") or "")
    if not any(k in (name+desc) for k in ("财经","股市","股票","投资","证券","基金","游资","涨停","短线","复盘","交易","A股","量化")): continue
    seen[uid]={"uid":uid,"name":name,"desc":desc,"fans":fans,"followers":u.get("followers_count"),"profile":u.get("profile_url")}
  time.sleep(0.25)
 print("q",q,"users",len(seen),flush=True)
json.dump(list(seen.values()),open(OUT/"bloggers.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(seen),flush=True)
