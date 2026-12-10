# -*- coding: utf-8 -*-
"""微博话题/超话内容流采集（A股/股票/股市），发现博主与图片。"""
import requests,json,re,time,urllib.parse
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["#A股#","#股票#","#股市#","#A股超话#","#股市超话#"]
authors={};posts=[]
for q in queries:
 for page in range(1,4):
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":"231522type=1&t=10&q="+urllib.parse.quote(q),"page":page},timeout=15).json()
  except Exception:break
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not m:continue
   u=m.get("user") or {};uid=str(u.get("id") or "");name=u.get("screen_name") or ""
   txt=re.sub(r"<[^>]+>"," ",m.get("text") or "");txt=re.sub(r"\s+"," ",txt).strip()
   pics=[(p.get("large") or {}).get("url") or p.get("url") for p in (m.get("pics") or [])]
   if uid:authors[uid]={"uid":uid,"name":name,"fans":u.get("followers_count"),"verified":u.get("verified"),"reason":u.get("verified_reason") or ""}
   posts.append({"query":q,"created":m.get("created_at"),"uid":uid,"name":name,"text":txt[:300],"pics":pics,"mid":m.get("id")})
  time.sleep(0.3)
(K/"topic_feed.json").write_text(json.dumps({"authors":list(authors.values()),"posts":posts},ensure_ascii=False,indent=1),encoding="utf-8")
print("queries",len(queries),"authors",len(authors),"posts",len(posts),flush=True)
for a in list(authors.values())[:20]:print(a["uid"],a["name"],a.get("fans"),a.get("verified"),a.get("reason"))
