import json,hashlib,time,urllib.parse,re
from pathlib import Path
import requests
A=Path(r"E:/quant-dragon/artifacts");D=Path(r"E:/quant-dragon/distillation");S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://space.bilibili.com/"})
for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
S.get("https://www.bilibili.com/",timeout=20);nav=S.get("https://api.bilibili.com/x/web-interface/nav",timeout=20).json();w=nav.get("data",{}).get("wbi_img") or {}
tab=[46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,36,20,34,44,52]
a=re.sub(r"\.[^.]+$","",w.get("img_url","").split("/")[-1])+re.sub(r"\.[^.]+$","",w.get("sub_url","").split("/")[-1]);mk="".join(a[i] for i in tab)[:32]
def signed(p):
 p={**p,"wts":int(time.time())};q=urllib.parse.urlencode(sorted(p.items()));p["w_rid"]=hashlib.md5((q+mk).encode()).hexdigest();return p
def fetch(uid):
 allv=[]
 for pn in range(1,31):
  p=signed({"mid":uid,"ps":50,"pn":pn,"order":"pubdate","platform":"web"});j=S.get("https://api.bilibili.com/x/space/wbi/arc/search",params=p,timeout=20).json()
  if j.get("code")!=0:print(uid,"code",j.get("code"),j.get("message"));break
  d=(j.get("data") or {}).get("list") or {};v=d.get("vlist") or []
  if not v:break
  allv+=v
  if len(v)<50:break
  time.sleep(2.5)
 return allv
for uid,name in [("1124741569","gulin"),("625315686","taoge"),("95391373","chenxiaoqun")]:
 v=fetch(uid);out=D/"data/lists"/f"bili_up_{uid}_videos_full.json";out.write_text(json.dumps({"uid":uid,"name":name,"fetched":len(v),"videos":v},ensure_ascii=False,indent=1),encoding="utf-8");print("saved",name,len(v),flush=True)
