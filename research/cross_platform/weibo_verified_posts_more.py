# -*- coding: utf-8 -*-
"""为367活跃认证创作者补抓2-6页，合并posts。"""
import requests,json,time,re,email.utils
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";OUT=K/"verified_posts";OUT.mkdir(exist_ok=True)
data=[b for b in json.loads((K/"verified_active.json").read_text(encoding="utf-8")) if b.get("active")]
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
def fetch(b):
 uid=b["uid"];rows=list(b.get("posts") or [])
 for page in range(2,7):
  try:j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{uid}","page":page},timeout=15).json()
  except Exception:break
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not m:continue
   txt=re.sub(r"<[^>]+>"," ",m.get("text") or "");txt=re.sub(r"\s+"," ",txt).strip()
   rows.append({"id":m.get("id"),"created_at":m.get("created_at"),"text":txt,"pics":[(p.get("large") or {}).get("url") or p.get("url") for p in (m.get("pics") or [])],"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0})
  time.sleep(0.3)
 return uid,rows
for n,b in enumerate(data,1):
 uid,rows=fetch(b)
 (OUT/f"{uid}.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
 if n%20==0:print("done",n,"/",len(data),"posts",sum(len(json.loads(p.read_text(encoding='utf-8'))) for p in list(OUT.glob('*.json'))),flush=True)
print("DONE",len(data),flush=True)
