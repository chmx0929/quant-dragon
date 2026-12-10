# -*- coding: utf-8 -*-
"""用微博认证身份搜索发现个人财经创作者（比粉丝榜更准）。"""
import requests,re,json,time
from pathlib import Path
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");OUT=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://s.weibo.com/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["投资内容创作者 财经观察官","投资内容创作者","财经观察官","财经博主 股票","实盘 投资内容创作者","游资 投资内容创作者","短线 财经观察官","股票 财经观察官","交易 投资内容创作者","复盘 财经观察官"]
seen={}
def fans(x):
 s=str(x or "").replace("粉丝：","").strip()
 try:
  if "万" in s:return int(float(s.replace("万",""))*10000)
  if "亿" in s:return int(float(s.replace("亿",""))*100000000)
  return int(float(s))
 except:return 0
for q in queries:
 for page in range(1,6):
  try:
   r=S.get("https://s.weibo.com/user",params={"q":q,"page":page},timeout=20);soup=BeautifulSoup(r.text,"html.parser")
  except Exception:break
  cards=soup.select("div.card-wrap")
  if not cards:break
  for card in cards:
   a=card.select_one("a.name")
   if not a:continue
   uid=a.get("href","").split("/u/")[-1].split("?")[0]
   name=a.get("nick-name") or a.get_text(strip=True)
   ps=card.select("div.info p");reason=ps[0].get_text(" ",strip=True) if ps else ""
   fansp=re.search(r"粉丝：([^< ]+)",card.get_text(" ",strip=True));f=fansp.group(1) if fansp else "0"
   if uid and uid not in seen:seen[uid]={"uid":uid,"name":name,"verified_reason":reason,"fans":f,"fansn":fans(f),"query":q}
  time.sleep(0.3)
 print("q",q,"total",len(seen),flush=True)
 # keep verified finance
fin=[]
for b in seen.values():
 r=b["verified_reason"]
 if not any(k in r for k in ("投资内容创作者","财经观察官","财经博主","投资者","基金","证券","私募","交易员","证券分析师")):continue
 fin.append(b)
fin.sort(key=lambda x:-x["fansn"])
(OUT/"verified_creators.json").write_text(json.dumps(fin,ensure_ascii=False,indent=1),encoding="utf-8")
print("seen",len(seen),"verified",len(fin),flush=True)
for b in fin[:30]:print(b["name"],b["fans"],b["verified_reason"][:60],flush=True)
