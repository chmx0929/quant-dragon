# -*- coding: utf-8 -*-
"""Chrome抓微博股市频道（不用API）。

默认页面：https://weibo.com/hot/weibo/1028031288
- 用户提供的股市频道；
- 滚动加载 article，过滤股票关键词；
- 仅研究，不改P01。
"""
import json,time,re,hashlib
from pathlib import Path
from playwright.sync_api import sync_playwright
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";CHROME=r"C:/Program Files/Google/Chrome/Application/chrome.exe";UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
ck=json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8"))
terms=["股票","A股","涨停","个股","买入","卖出","持仓","成本","板块","复盘","实盘","游资","龙头","市值","概念","题材","指数","跌停","连板"]
seen=set();out=[]
with sync_playwright() as p:
 b=p.chromium.launch(headless=False,executable_path=CHROME,args=["--no-sandbox","--disable-blink-features=AutomationControlled"])
 ctx=b.new_context(viewport={"width":1400,"height":1000},locale="zh-CN",user_agent=UA);ctx.add_cookies([{k:v for k,v in c.items() if k in ("name","value","domain","path","expires","httpOnly","secure","sameSite")} for c in ck if c.get("name")])
 pg=ctx.new_page();pg.goto("https://weibo.com/hot/weibo/1028031288",wait_until="domcontentloaded",timeout=60000);time.sleep(10)
 for i in range(22):
  pg.mouse.wheel(0,1400);time.sleep(2.0)
  items=pg.evaluate("""() => Array.from(document.querySelectorAll('article')).map(a=>{
    const links=Array.from(a.querySelectorAll('a[href*="weibo.com/u/"]')).map(x=>({t:(x.innerText||'').trim(),h:x.href}));
    const imgs=Array.from(a.querySelectorAll('img')).map(x=>x.src).filter(s=>s&&s.includes('sinaimg'));
    return {text:(a.innerText||'').trim(),links,imgs};
  })""")
  for it in items:
   t=it.get("text") or "";h=hashlib.md5(t.encode()).hexdigest()
   if not t or h in seen or not any(k in t for k in terms):continue
   seen.add(h);author="";uid=""
   for l in it.get("links") or []:
    if l.get("t") and not re.fullmatch(r"\d+",l.get("t")):
     author=l.get("t");m=re.search(r"/u/(\d+)",l.get("h") or "");uid=m.group(1) if m else "";break
   out.append({"ts":time.strftime("%Y-%m-%dT%H:%M:%S"),"author":author,"uid":uid,"text":t[:1500],"pics":[u for u in it.get("imgs") or [] if "tvax" not in u][:3]})
 print("collected",len(out),flush=True)
 b.close()
(K/"chrome_feed.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("saved",len(out),flush=True)
for x in out[:15]:print(x["author"],x["text"][:100])
