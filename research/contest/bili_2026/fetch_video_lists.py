# -*- coding: utf-8 -*-
import requests,json,time,hashlib,urllib.parse,re
from pathlib import Path
A=Path(r"E:/quant-dragon/artifacts");OUT=A/"bili_contest";OUT.mkdir(exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://space.bilibili.com/"})
for line in (A/"bili_cookies.txt").read_text(encoding="utf-8",errors="replace").splitlines():
 if not line or line.startswith("#"):continue
 p=line.split("\t")
 if len(p)>=7 and "bilibili.com" in p[0]:S.cookies.set(p[5],p[6],domain=p[0].lstrip("."),path=p[2] or "/")
S.get("https://www.bilibili.com/",timeout=20)
nav=S.get("https://api.bilibili.com/x/web-interface/nav",timeout=20).json();w=nav.get("data",{}).get("wbi_img") or {}
tab=[46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,36,20,34,44,52]
a=re.sub(r"\.[^.]+$","",w.get("img_url","").split("/")[-1])+re.sub(r"\.[^.]+$","",w.get("sub_url","").split("/")[-1]);mk="".join(a[i] for i in tab)[:32]
def signed(p):
 p={**p,"wts":int(time.time())};q=urllib.parse.urlencode(sorted(p.items()));p["w_rid"]=hashlib.md5((q+mk).encode()).hexdigest();return p
def fetch(uid):
 allv=[];total=None
 for pn in range(1,21):
  p=signed({"mid":uid,"ps":50,"pn":pn,"order":"pubdate","platform":"web"})
  try:r=S.get("https://api.bilibili.com/x/space/wbi/arc/search",params=p,timeout=20);j=r.json()
  except Exception as e:print(uid,pn,"ERR",type(e).__name__,flush=True);break
  if j.get("code")!=0:print(uid,pn,"CODE",j.get("code"),j.get("message"),flush=True);break
  d=(j.get("data") or {}).get("list") or {};v=d.get("vlist") or [];page=d.get("page") or {}
  if total is None:total=page.get("count");print(uid,"total",total,flush=True)
  if not v:break
  allv+=v
  if len(allv)>=(total or 0):break
  time.sleep(4)
 return total,allv
res={}
for uid in ["3706966528494365","95391373"]:
 total,v=fetch(uid);res[uid]={"uid":uid,"total":total,"videos":v};print(uid,"fetched",len(v),flush=True);time.sleep(3)
(OUT/"videos_all.json").write_text(json.dumps(res,ensure_ascii=False,indent=1),encoding="utf-8")