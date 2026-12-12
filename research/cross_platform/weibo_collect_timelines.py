# -*- coding: utf-8 -*-
"""历史语料采集。导入时使用本地登录态联网并写 posts/，不负责盘中追踪或方向台账。"""
import requests,json,time,re
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"weibo_kol";POSTS=OUT/"posts";POSTS.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
def fans_num(x):
 try:
  s=str(x or "0").replace("粉丝：","").strip()
  if "万" in s: return int(float(s.replace("万",""))*10000)
  if "亿" in s: return int(float(s.replace("亿",""))*100000000)
  return int(float(s))
 except: return 0
bloggers=json.loads((OUT/"bloggers.json").read_text(encoding="utf-8"))
for b in bloggers: b["fans_num"]=fans_num(b.get("fans") or b.get("followers"))
bloggers.sort(key=lambda x:-x["fans_num"])
picks=bloggers[:100]
print("picks",len(picks),[(b["name"],b["fans_num"]) for b in picks[:10]],flush=True)
for n,b in enumerate(picks,1):
 uid=b["uid"];rows=[]
 for page in range(1,13):
  try:
   j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"107603{uid}","page":page},timeout=15).json()
  except Exception: break
  cards=(j.get("data") or {}).get("cards") or []
  if not cards: break
  for c in cards:
   m=c.get("mblog") or c.get("card_group") or {}
   if isinstance(m,list):
    m=m[0].get("mblog") if m else {}
   if not isinstance(m,dict): continue
   mid=str(m.get("id") or "")
   if not mid: continue
   text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=re.sub(r"\s+"," ",text).strip()
   if len(text)<20: continue
   rows.append({"id":mid,"uid":uid,"name":b["name"],"created_at":m.get("created_at"),"text":text,"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0})
  time.sleep(0.3)
 (POSTS/f"{uid}.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
 print("u",n,uid,b["name"],"posts",len(rows),flush=True)
json.dump([{"uid":b["uid"],"name":b["name"],"fans":b["fans_num"]} for b in picks],open(OUT/"picked_bloggers.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",flush=True)
