# -*- coding: utf-8 -*-
"""从股票/短线搜索帖子中收集作者UID。"""
import requests,re,json,time
from pathlib import Path
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://s.weibo.com/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["股票","A股","短线","游资","涨停","复盘","打板","低吸","龙头","题材","实盘","集合竞价","情绪周期","连板","首板","交易","投资","财经","大盘","妖股"]
authors={}
for q in queries:
 for page in range(1,11):
  try:
   r=S.get("https://s.weibo.com/weibo",params={"q":q,"page":page},timeout=20);soup=BeautifulSoup(r.text,"html.parser")
  except Exception:break
  cards=soup.select("div.card-wrap")
  if not cards:break
  for card in cards:
   a=card.select_one("a.name")
   if not a:continue
   uid=a.get("href","").split("/u/")[-1].split("?")[0];name=a.get("nick-name") or a.get_text(strip=True)
   if uid and uid not in authors:authors[uid]={"uid":uid,"name":name,"source_query":q}
  time.sleep(0.2)
 print("q",q,"authors",len(authors),flush=True)
json.dump(list(authors.values()),open(K/"authors_harvest.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(authors),flush=True)
