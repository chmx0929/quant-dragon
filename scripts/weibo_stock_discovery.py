# -*- coding: utf-8 -*-
"""按股票名反查微博作者，发现未认证实盘博主。"""
import requests,re,json,time,datetime
from pathlib import Path
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://s.weibo.com/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
stocks=["中京电子","华东重机","东方海洋","国民技术","常山北明","创益通","华胜天成","航天电子"]
seen={};posts=0
for stock in stocks:
 for page in [1,2]:
  try:r=S.get("https://s.weibo.com/weibo",params={"q":stock,"page":page},timeout=20);soup=BeautifulSoup(r.text,"html.parser")
  except Exception:break
  cards=soup.select("div.card-wrap")
  if not cards:break
  for card in cards:
   a=card.select_one("a.name");txt=card.select_one("p.txt");frm=card.select_one("div.from")
   if not a or not txt:continue
   href=a.get("href") or "";m=re.search(r"weibo\.com/(?:u/)?(\d+)",href)
   if not m:continue
   uid=m.group(1);name=a.get("nick-name") or a.get_text(strip=True);body=txt.get_text(" ",strip=True);src=frm.get_text(" ",strip=True) if frm else ""
   img=bool(card.select_one("div.media-piclist, div[node-type=fl_pic_list]"))
   if uid not in seen:seen[uid]={"uid":uid,"name":name,"fans":"","stock":stock,"sample":body[:120],"source":src,"has_img":img,"posts":0}
   seen[uid]["posts"]+=1;posts+=1
  time.sleep(0.5)
(K/"stock_discovered.json").write_text(json.dumps(list(seen.values()),ensure_ascii=False,indent=1),encoding="utf-8")
print("stocks",len(stocks),"authors",len(seen),"posts",posts,flush=True)
for b in sorted(seen.values(),key=lambda x:-x["posts"])[:20]:print(b["uid"],b["name"],b["posts"],b["has_img"],b["stock"],b["sample"][:60])
