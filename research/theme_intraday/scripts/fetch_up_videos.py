# -*- coding: utf-8 -*-
"""抓取来去由心最新视频列表（B站搜索接口，按作者精确过滤）。"""
import json,re,time,requests
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");OUT=Path(r"E:/quant-dragon/research/theme_intraday/videos.json")
s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://search.bilibili.com/"})
for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):s.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
queries=["来去由心","来去由心 盘前预案","来去由心 主题","来去由心 复盘","来去由心 低吸","来去由心 龙头"]
vids={ }
for q in queries:
 for page in range(1,4):
  try:j=s.get("https://api.bilibili.com/x/web-interface/search/type",params={"search_type":"video","keyword":q,"page":page},timeout=20).json()
  except Exception:break
  for v in (j.get("data") or {}).get("result") or []:
   if v.get("author")!="来去由心":continue
   bv=v.get("bvid")
   if not bv:continue
   title=re.sub(r"<[^>]+>","",v.get("title") or "")
   vids[bv]={"bvid":bv,"title":title,"pubdate":v.get("pubdate"),"duration":v.get("duration"),"play":v.get("play"),"desc":re.sub(r"<[^>]+>","",v.get("description") or "")[:300]}
  time.sleep(0.8)
rows=sorted(vids.values(),key=lambda x:x.get("pubdate") or 0,reverse=True)
OUT.write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
print("videos",len(rows));
for x in rows[:15]:print(x["bvid"],x.get("pubdate"),x["title"][:60])
