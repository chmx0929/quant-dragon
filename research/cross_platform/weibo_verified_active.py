# -*- coding: utf-8 -*-
"""506认证创作者活跃筛选：抓最新1页，7天内有帖为活跃。"""
import requests,json,time,re,email.utils
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
bs=json.loads((K/"verified_browser.json").read_text(encoding="utf-8"))[:600]
out=[]
for n,b in enumerate(bs,1):
 uid=b["uid"];latest="";posts=[]
 try:
  j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{uid}","page":1},timeout=15).json()
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not m:continue
   try:d=email.utils.parsedate_to_datetime(m.get("created_at") or "").strftime("%Y%m%d")
   except:continue
   latest=max(latest,d)
   txt=re.sub(r"<[^>]+>"," ",m.get("text") or "");txt=re.sub(r"\s+"," ",txt).strip()
   posts.append({"id":m.get("id"),"created_at":m.get("created_at"),"text":txt,"pics":[(p.get("large") or {}).get("url") or p.get("url") for p in (m.get("pics") or [])],"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0})
 except Exception:pass
 b2=dict(b);b2["latest"]=latest;b2["posts"]=posts;b2["active"]=latest>="20261203";out.append(b2)
 if n%50==0:print("checked",n,"/",len(bs),"active",sum(1 for x in out if x["active"]),flush=True)
 time.sleep(0.35)
(K/"verified_active.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("DONE total",len(out),"active",sum(1 for x in out if x["active"]),flush=True)
