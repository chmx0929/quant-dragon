# -*- coding: utf-8 -*-
"""大规模认证财经创作者发现（s.weibo.com/user 多查询多页）。"""
import requests,re,json,time
from pathlib import Path
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://s.weibo.com/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
base=["投资内容创作者","财经观察官","财经博主","股票博主","证券分析师","私募基金经理","交易员","游资","实盘","短线","复盘","龙头","打板","低吸","量价","集合竞价","题材","情绪周期","交易","投资"]
suf=["股票","A股","短线","实盘","复盘","龙头","打板","低吸","交易","投资","游资","题材"]
queries=list(dict.fromkeys([f"{a} {b}" for a in base for b in suf] + base))[:120]
def fans(x):
 s=str(x or "").replace("粉丝：","").strip()
 try:
  if "万" in s:return int(float(s.replace("万",""))*10000)
  if "亿" in s:return int(float(s.replace("亿",""))*100000000)
  return int(float(s))
 except:return 0
seen={}
for qi,q in enumerate(queries):
 for page in range(1,11):
  try:
   r=S.get("https://s.weibo.com/user",params={"q":q,"page":page},timeout=15);soup=BeautifulSoup(r.text,"html.parser")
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
  time.sleep(0.15)
 print("q",qi+1,"/",len(queries),"total",len(seen),flush=True)
fin=[b for b in seen.values() if any(k in b["verified_reason"] for k in ("投资内容创作者","财经观察官","财经博主","投资者","基金","证券","私募","交易员","证券分析师"))]
fin.sort(key=lambda x:-x["fansn"])
(K/"verified_creators_all.json").write_text(json.dumps(fin,ensure_ascii=False,indent=1),encoding="utf-8")
print("seen",len(seen),"verified",len(fin),flush=True)
for b in fin[:15]:print(b["name"],b["fans"],b["verified_reason"][:50],flush=True)
