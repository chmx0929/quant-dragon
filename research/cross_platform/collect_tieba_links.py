# -*- coding: utf-8 -*-
import json,time
from pathlib import Path
from playwright.sync_api import sync_playwright
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"tieba_corpus";OUT.mkdir(exist_ok=True)
CHROME=r"C:/Program Files/Google/Chrome/Application/chrome.exe";UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
cookies=json.loads((A/"tieba_cookies.json").read_text(encoding="utf-8"))
queries=["集合竞价 涨停","龙头战法","情绪周期 短线","首板 涨停","一进二","弱转强","涨停回马枪","短线复盘","游资 心法","量价 选股"]
rows=[]
with sync_playwright() as p:
 b=p.chromium.launch(headless=True,executable_path=CHROME,args=["--no-sandbox","--disable-dev-shm-usage"])
 ctx=b.new_context(viewport={"width":1280,"height":900},locale="zh-CN",user_agent=UA)
 ctx.add_cookies([{k:v for k,v in c.items() if k in ("name","value","domain","path","expires","httpOnly","secure","sameSite")} for c in cookies if c.get("name")])
 pg=ctx.new_page()
 for q in queries:
  try:
   pg.goto("https://tieba.baidu.com/f/search/res?ie=utf-8&qw="+q,wait_until="domcontentloaded",timeout=60000);time.sleep(5)
   items=pg.evaluate("""() => Array.from(document.querySelectorAll('a')).map(a=>({t:(a.innerText||'').trim(),h:a.href})).filter(x=>x.t.length>=6 && x.h.includes('/p/'))""")
   n=0; seen=set()
   for x in items:
    if x["h"] in seen: continue
    seen.add(x["h"]);rows.append({"query":q,"title":x["t"],"url":x["h"]});n+=1
    if n>=10: break
  except Exception as e: print("ERR",q,type(e).__name__,flush=True)
 b.close()
(A/"tieba_search_links.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
json.dump({"queries":queries,"links":len(rows)},open(A/"tieba_corpus_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(rows),flush=True)
