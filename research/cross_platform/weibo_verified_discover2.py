# -*- coding: utf-8 -*-
import requests,re,json,time
from pathlib import Path
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");OUT=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://s.weibo.com/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["投资内容创作者 股票","投资内容创作者 短线","投资内容创作者 游资","投资内容创作者 实盘","投资内容创作者 复盘","财经观察官 股票","财经观察官 游资","财经观察官 实盘","财经观察官 短线","财经观察官 复盘","财经博主 短线","财经博主 复盘","财经博主 股票","股票博主 实盘","游资 财经观察官","短线 财经观察官","投资内容创作者 交易","投资内容创作者 打板","投资内容创作者 低吸","投资内容创作者 龙头"]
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
   uid=a.get("href","").split("/u/")[-1].split("?")[0];name=a.get("nick-name") or a.get_text(strip=True)
   ps=card.select("div.info p");reason=ps[0].get_text(" ",strip=True) if ps else ""
   fp=re.search(r"粉丝：([^< ]+)",card.get_text(" ",strip=True));f=fp.group(1) if fp else "0"
   if uid and uid not in seen:seen[uid]={"uid":uid,"name":name,"verified_reason":reason,"fans":f,"fansn":fans(f),"query":q}
  time.sleep(0.25)
 print("q",q,"total",len(seen),flush=True)
 fin=[b for b in seen.values() if any(k in b["verified_reason"] for k in ("投资内容创作者","财经观察官","财经博主","投资者","基金","证券","私募","交易员","证券分析师"))]
 fin.sort(key=lambda x:-x["fansn"])
(OUT/"verified_creators2.json").write_text(json.dumps(fin,ensure_ascii=False,indent=1),encoding="utf-8")
print("verified",len(fin),flush=True)
for b in fin[:20]:print(b["name"],b["fans"],b["verified_reason"][:50],flush=True)
