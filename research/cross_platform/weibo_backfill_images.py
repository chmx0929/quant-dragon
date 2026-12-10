# -*- coding: utf-8 -*-
"""回补近1-2个月微博帖子图片元数据（不OCR）。"""
import requests,json,time,re
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";OUT=K/"posts_with_pics";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
picked=json.loads((K/"picked_bloggers.json").read_text(encoding="utf-8"))
total_posts=0;total_imgs=0
for n,b in enumerate(picked,1):
 uid=b["uid"];rows=[]
 for page in range(1,13):
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{uid}","page":page},timeout=15).json()
  except Exception:break
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not isinstance(m,dict) or not m:continue
   text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=re.sub(r"\s+"," ",text).strip()
   pics=[]
   for p in m.get("pics") or []:
    u=(p.get("large") or {}).get("url") or p.get("url")
    if u:pics.append({"pid":p.get("pid"),"url":u})
   rows.append({"id":m.get("id"),"created_at":m.get("created_at"),"text":text,"pics":pics,"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0,"uid":uid,"name":b["name"]})
   total_imgs+=len(pics)
  time.sleep(0.3)
 (OUT/f"{uid}.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
 total_posts+=len(rows)
 print("u",n,uid,b["name"],"posts",len(rows),"imgs",sum(len(x["pics"]) for x in rows),flush=True)
json.dump({"posts":total_posts,"images":total_imgs,"bloggers":len(picked)},open(K/"images_backfill_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",total_posts,total_imgs,flush=True)
