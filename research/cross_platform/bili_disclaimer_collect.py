# -*- coding: utf-8 -*-
"""B站免责声明/选股视频元数据采集。"""
import requests,json,time,re,html
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");OUT=A/"bili_r3";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://search.bilibili.com/"})
for line in (A/"bili_cookies.txt").read_text(encoding="utf-8",errors="replace").splitlines():
 if not line or line.startswith("#"):continue
 p=line.split("\t")
 if len(p)>=7 and "bilibili.com" in p[0]:S.cookies.set(p[5],p[6],domain=p[0].lstrip("."),path=p[2] or "/")
S.get("https://www.bilibili.com/",timeout=20)
queries=["投资有风险 请谨慎甄别","选股 实盘","复盘 选股","今日操作 A股","股票 推荐","投资有风险"]
seen={}
for q in queries:
 for page in range(1,11):
  try:r=S.get("https://api.bilibili.com/x/web-interface/search/all/v2",params={"keyword":q,"page":page},timeout=15);j=r.json()
  except Exception:break
  vid=[]
  for x in (j.get("data") or {}).get("result") or []:
   if x.get("result_type")=="video":vid=x.get("data") or []
  if not vid:break
  for v in vid:
   b=v.get("bvid")
   if not b or b in seen:continue
   seen[b]={"bvid":b,"title":re.sub(r"<[^>]+>","",html.unescape(str(v.get("title") or ""))),"description":re.sub(r"<[^>]+>","",html.unescape(str(v.get("description") or ""))),"author":v.get("author"),"mid":v.get("mid"),"pubdate":v.get("pubdate"),"play":v.get("play"),"query":q}
  time.sleep(0.25)
 print("q",q,"total",len(seen),flush=True)
(OUT/"videos.json").write_text(json.dumps(list(seen.values()),ensure_ascii=False,indent=1),encoding="utf-8")
print("DONE",len(seen),flush=True)
