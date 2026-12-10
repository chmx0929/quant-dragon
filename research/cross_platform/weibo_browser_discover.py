# -*- coding: utf-8 -*-
"""浏览器渲染版认证财经创作者发现。"""
import json,time,urllib.parse,re
from pathlib import Path
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";CHROME=r"C:/Program Files/Google/Chrome/Application/chrome.exe";UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
queries=["投资内容创作者","财经观察官","财经博主","股票博主","投资内容创作者 股票","投资内容创作者 短线","财经观察官 股票","财经观察官 游资","财经博主 短线","财经博主 复盘"]
def fansnum(s):
 s=str(s or "0").replace("粉丝：","").strip()
 try:
  if "万" in s:return int(float(s.replace("万",""))*10000)
  if "亿" in s:return int(float(s.replace("亿",""))*100000000)
  return int(float(s))
 except:return 0
seen={}
with sync_playwright() as p:
 b=p.chromium.launch(headless=False,executable_path=CHROME,args=["--no-sandbox","--disable-blink-features=AutomationControlled"])
 ctx=b.new_context(viewport={"width":1280,"height":900},locale="zh-CN",user_agent=UA)
 ck=json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8"));ctx.add_cookies([{k:v for k,v in c.items() if k in ("name","value","domain","path","expires","httpOnly","secure","sameSite")} for c in ck if c.get("name")])
 pg=ctx.new_page()
 for q in queries:
  for page in range(1,11):
   try:
    pg.goto("https://s.weibo.com/user?"+urllib.parse.urlencode({"q":q,"page":page}),wait_until="domcontentloaded",timeout=60000);time.sleep(2.5)
    soup=BeautifulSoup(pg.content(),"html.parser");rows=[]
    for a in soup.select("a.name"):
     uid=(a.get("href") or "").split("/u/")[-1].split("?")[0]
     info=a.find_parent("div",class_="info")
     ps=info.select("p") if info else []
     reason=ps[0].get_text(" ",strip=True) if ps else ""
     fanm=re.search(r"粉丝：([^\n<]+)",info.get_text(" ",strip=True)) if info else None
     rows.append({"name":a.get("nick-name") or a.get_text(strip=True),"uid":uid,"reason":reason,"fans":fanm.group(1) if fanm else ""})
   except Exception as e:print("ERR",q,page,type(e).__name__,flush=True);break
   for r in rows:
    uid=str(r.get("uid") or "").split("?")[0]
    if not uid:continue
    if uid not in seen:seen[uid]={**r,"uid":uid,"query":q,"fansn":fansnum(r.get("fans"))}
   print("q",q,"page",page,"rows",len(rows),"total",len(seen),flush=True)
   if not rows:break
  if len(seen)>=500:break
 b.close()
fin=[b for b in seen.values() if any(k in b.get("reason","") for k in ("投资内容创作者","财经观察官","财经博主","投资者","基金","证券","私募","交易员","证券分析师"))]
fin.sort(key=lambda x:-x["fansn"])
(K/"verified_browser.json").write_text(json.dumps(fin,ensure_ascii=False,indent=1),encoding="utf-8")
print("seen",len(seen),"verified",len(fin),flush=True)
for b in fin[:15]:print(b["name"],b["fans"],b["reason"][:50],flush=True)
