# -*- coding: utf-8 -*-
"""批量查作者认证+近期活跃。"""
import requests,json,time,re,email.utils
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
authors=json.loads((K/"authors_harvest.json").read_text(encoding="utf-8"))
def one(a):
 uid=a["uid"]
 try:
  j=S.get("https://m.weibo.cn/api/container/getIndex",params={"type":"uid","value":uid},timeout=15).json()
  u=(j.get("data") or {}).get("userInfo") or {}
  if not u:return None
  dates=[];last=""
  for c in (j.get("data") or {}).get("cards") or []:
   m=c.get("mblog") or {}
   if not m:continue
   try:d=email.utils.parsedate_to_datetime(m.get("created_at") or "").strftime("%Y%m%d");dates.append(d)
   except:pass
  if dates:last=max(dates)
  return {"uid":uid,"name":u.get("screen_name") or a["name"],"verified_reason":u.get("verified_reason") or "","description":u.get("description") or "","followers":u.get("followers_count") or "","verified":u.get("verified"),"last_post":last,"query":a.get("source_query")}
 except Exception:return None
out=[]
with ThreadPoolExecutor(max_workers=4) as ex:
 for n,r in enumerate(ex.map(one,authors),1):
  if r:out.append(r)
  if n%200==0:print("checked",n,"/",len(authors),flush=True)
(K/"profiles_verified.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("profiles",len(out),flush=True)
