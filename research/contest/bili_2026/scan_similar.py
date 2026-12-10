# -*- coding: utf-8 -*-
"""扫描类似向阳阳阳阳的B站UP：财经复盘/实盘/板块/选股。"""
import requests,json,time,re
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");K=A/"bili_contest";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://search.bilibili.com/"})
for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
queries=["每日复盘 股票","A股 实盘 选股","板块 轮动 股票","短线 复盘 股票","趋势 交易 股票","ETF 板块 投资","游资 复盘","量化 选股 实盘","财经 博主 复盘","选股 方法 股票"]
authors={};videos={}
for q in queries:
 for page in range(1,4):
  try:j=S.get("https://api.bilibili.com/x/web-interface/search/type",params={"search_type":"video","keyword":q,"page":page},timeout=20).json()
  except:break
  res=(j.get("data") or {}).get("result") or []
  for v in res:
   bv=v.get("bvid");mid=str(v.get("mid") or "");name=v.get("author") or ""
   if not bv or not mid:continue
   videos[bv]={"bvid":bv,"title":re.sub(r"<[^>]+>","",v.get("title") or ""),"author":name,"mid":mid,"pubdate":v.get("pubdate"),"duration":v.get("duration"),"description":re.sub(r"<[^>]+>","",v.get("description") or "")[:500],"play":v.get("play")}
   a=authors.setdefault(mid,{"mid":mid,"name":name,"videos":[],"queries":[]})
   if bv not in a["videos"]:a["videos"].append(bv)
   if q not in a["queries"]:a["queries"].append(q)
  time.sleep(1.0)
 print(q,"authors",len(authors),"videos",len(videos),flush=True)
# rank authors by known videos count
al=sorted(authors.values(),key=lambda x:-len(x["videos"]))
(K/"similar_up_scan.json").write_text(json.dumps({"queries":queries,"authors":al,"videos":list(videos.values())},ensure_ascii=False,indent=1),encoding="utf-8")
print("saved authors",len(al),"videos",len(videos))
for a in al[:20]:print(a["mid"],a["name"],len(a["videos"]))
