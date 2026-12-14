import json,time,requests
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
A=Path(r"E:/quant-dragon/artifacts");S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
def jget(u,p=None):
 for _ in range(3):
  try:
   j=S.get(u,params=p,timeout=20).json()
   if j.get("code")==0:return j
  except Exception:pass
  time.sleep(1)
 return {}
def text_from_sub(sub):return " ".join(str(x.get("content","")) for x in (sub.get("body") or []) if isinstance(x,dict)).strip()
def work(v):
 bv=v["bvid"];view=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":bv}).get("data") or {};aid=view.get("aid");cid=view.get("cid");txt="";src=""
 for ep,params in [("x/player/wbi/v2",{"aid":aid,"cid":cid}),("x/player/wbi/v2",{"bvid":bv,"cid":cid})]:
  subs=((jget("https://api.bilibili.com/"+ep,params).get("data") or {}).get("subtitle") or {}).get("subtitles") or []
  for s in subs:
   if s.get("lan")=="ai-zh":
    u=s.get("subtitle_url") or "";u="https:"+u if u.startswith("//") else u
    try:
     j=requests.get(u,timeout=30).json();t=text_from_sub(j)
     if t:txt=t;src=ep;break
    except Exception:pass
  if txt:break
 return bv,{"cid":cid,"aid":aid,"pubdate":view.get("pubdate"),"duration":view.get("duration"),"title":view.get("title"),"transcript":txt,"src":src}
for uid,name in [("3706972811561025","tudou"),("471949556","hailuo"),("3706966528494365","xiangyang")]:
 items=json.load(open(A/f"bili_up_{uid}_videos_full.json",encoding="utf-8"))["videos"];d={};print("start",name,len(items),flush=True)
 with ThreadPoolExecutor(max_workers=8) as ex:
  for n,f in enumerate(as_completed([ex.submit(work,v) for v in items]),1):
   bv,r=f.result();d[bv]=r
   if n%200==0:print(name,n,"text",sum(1 for x in d.values() if x["transcript"]),flush=True)
 (A/f"subs_wbi_{name}.json").write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");print("done",name,len(d),"text",sum(1 for x in d.values() if x["transcript"]),flush=True)
