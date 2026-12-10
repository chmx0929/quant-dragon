# -*- coding: utf-8 -*-
"""低频重试空博主时间线。"""
import requests,json,time,re
from pathlib import Path
K=Path(r"E:/quant-dragon/artifacts/weibo_kol");OUT=K/"posts_v2"
bs=json.loads((K/"pool_v2.json").read_text(encoding="utf-8"))
empty=[b for b in bs if not (OUT/f"{b['uid']}.json").exists() or not json.loads((OUT/f"{b['uid']}.json").read_text(encoding="utf-8"))]
print("empty",len(empty),flush=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((K.parent/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
ok=0
for n,b in enumerate(empty,1):
 uid=b["uid"];rows=[]
 for page in range(1,9):
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{uid}","page":page},timeout=15).json()
  except Exception:break
  cards=(j.get("data") or {}).get("cards") or []
  if not cards:break
  for c in cards:
   m=c.get("mblog") or {}
   if not isinstance(m,dict) or not m:continue
   text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=re.sub(r"\s+"," ",text).strip()
   pics=[]
   for p in m.get("pics") or []:
    u=(p.get("large") or {}).get("url") or p.get("url")
    if u:pics.append({"pid":p.get("pid"),"url":u})
   rows.append({"id":m.get("id"),"created_at":m.get("created_at"),"text":text,"pics":pics,"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0,"uid":uid,"name":b["name"]})
  time.sleep(0.5)
 if rows:(OUT/f"{uid}.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8");ok+=1
 print("retry",n,"/",len(empty),uid,b["name"],"posts",len(rows),"ok",ok,flush=True)
 time.sleep(0.4)
print("DONE ok",ok,flush=True)
