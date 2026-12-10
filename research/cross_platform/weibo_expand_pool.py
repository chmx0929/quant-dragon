# -*- coding: utf-8 -*-
"""扩博主池：430个候选个人KOL中选300，抓1-2个月时间线。"""
import requests,json,time,re
from pathlib import Path
K=Path(r"E:/quant-dragon/artifacts/weibo_kol");OUT=K/"posts_v2";OUT.mkdir(exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((K.parent/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
def fans(x):
 s=str(x or "0").replace("粉丝：","").strip()
 try:
  if "万" in s:return int(float(s.replace("万",""))*10000)
  if "亿" in s:return int(float(s.replace("亿",""))*100000000)
  return int(float(s))
 except:return 0
bs=json.loads((K/"classified_bloggers.json").read_text(encoding="utf-8"))
for b in bs:b["fansn"]=fans(b.get("fans") or b.get("followers"))
bs.sort(key=lambda x:(-x["stock_score"],-x["fansn"]))
picks=bs[:300]
print("picks",len(picks),flush=True)
for n,b in enumerate(picks,1):
 uid=b["uid"];rows=[]
 for page in range(1,9):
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
  time.sleep(0.3)
 (OUT/f"{uid}.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
 print("u",n,"/",len(picks),uid,b["name"],"posts",len(rows),"imgs",sum(len(x["pics"]) for x in rows),flush=True)
json.dump([{"uid":b["uid"],"name":b["name"],"fans":b["fansn"],"score":b["stock_score"],"desc":b.get("desc")} for b in picks],open(K/"pool_v2.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",flush=True)
