# -*- coding: utf-8 -*-
"""B站视频字幕采集。"""
import requests,json,time,re
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");K=A/"bili_r3";OUT=K/"subs";OUT.mkdir(exist_ok=True);vids=json.loads((K/"videos.json").read_text(encoding="utf-8"))
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.bilibili.com/","Accept":"application/json"})
for line in (A/"bili_cookies.txt").read_text(encoding="utf-8",errors="replace").splitlines():
 if not line or line.startswith("#"):continue
 p=line.split("\t")
 if len(p)>=7 and "bilibili.com" in p[0]:S.cookies.set(p[5],p[6],domain=p[0].lstrip("."),path=p[2] or "/")
S.get("https://www.bilibili.com/",timeout=20)
ok=0;nosub=0;fail=0
for n,v in enumerate(vids,1):
 b=v["bvid"]
 try:
  j=S.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":b},timeout=15).json()
  if j.get("code")!=0:fail+=1;continue
  d=j["data"];cid=d["cid"];subs=(d.get("subtitle") or {}).get("list") or []
  if not subs:
   j2=S.get("https://api.bilibili.com/x/player/v2",params={"bvid":b,"cid":cid},timeout=15).json();subs=((j2.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
  if not subs:nosub+=1;(OUT/f"{b}.json").write_text(json.dumps({"bvid":b,"title":v["title"],"subtitle":[]},ensure_ascii=False),encoding="utf-8");continue
  su=subs[0];u=su.get("subtitle_url") or ""
  if u.startswith("//"):u="https:"+u
  body=S.get(u,timeout=15).json().get("body") or []
  (OUT/f"{b}.json").write_text(json.dumps({"bvid":b,"title":v["title"],"author":v.get("author"),"pubdate":v.get("pubdate"),"body":body},ensure_ascii=False,indent=1),encoding="utf-8")
  (OUT/f"{b}.txt").write_text("\n".join(str(x.get("content") or "") for x in body),encoding="utf-8")
  ok+=1
 except Exception:fail+=1
 if n%50==0:print("n",n,"ok",ok,"nosub",nosub,"fail",fail,flush=True)
 time.sleep(0.15)
json.dump({"ok":ok,"nosub":nosub,"fail":fail,"total":len(vids)},open(K/"sub_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",ok,nosub,fail,flush=True)
