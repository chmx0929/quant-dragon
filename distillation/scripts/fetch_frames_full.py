# -*- coding: utf-8 -*-
"""全量5帧OCR：为 distillation/data/videos 中新三位UP补齐5帧。只读研究，不改P01。"""
import json,io,time,queue
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,numpy as np
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
R=Path(__file__).resolve().parents[2];D=R/"distillation";OUT=D/"data/videos";COOK=R/"artifacts/bili_logged_cookies.json"
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
for c in json.loads(COOK.read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
Q=queue.Queue()
for _ in range(3):Q.put(RapidOCR())
def jget(u,p=None):
 for n in range(3):
  try:
   j=S.get(u,params=p,timeout=25).json()
   if j.get("code")==0:return j
  except Exception:pass
  time.sleep(1+n)
 return {}
def frames(bv,cid):
 j=jget("https://api.bilibili.com/x/player/videoshot",{"bvid":bv,"cid":cid,"index":1});d=j.get("data") or {};imgs=d.get("image") or [];idxs=d.get("index") or []
 if not imgs or not isinstance(idxs,list) or not idxs:return []
 try:
  u=imgs[0];u="https:"+u if u.startswith("//") else u;im=np.array(Image.open(io.BytesIO(requests.get(u,timeout=60).content)).convert("RGB"))
 except Exception:return []
 out=[];n=len(idxs);pos=sorted(set([0,n//4,n//2,3*n//4,n-1]))
 for p in pos:
  row,col=divmod(p,int(d.get("img_x_len") or 10));crop=im[row*int(d.get("img_y_size") or 270):(row+1)*int(d.get("img_y_size") or 270),col*int(d.get("img_x_size") or 480):(col+1)*int(d.get("img_x_size") or 480)]
  eng=Q.get()
  try:res,_=eng(crop);txt=" ".join(str(x[1]) for x in (res or []))
  except Exception:txt=""
  finally:Q.put(eng)
  out.append({"t":idxs[p],"text":txt})
 return out
def work(p):
 d=json.loads(p.read_text(encoding="utf-8"))
 if len(d.get("frames") or [])>=5:return d["bvid"],"skip",len(d.get("frames") or [])
 view=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":d["bvid"]}).get("data") or {};d["frames"]=frames(d["bvid"],str(view.get("cid")));p.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return d["bvid"],"ok",len(d["frames"])
files=[]
for uid in ["3546929266952873","11430504","1593359860","3706972811561025","471949556","3706966528494365","1124741569","625315686","95391373","415328137","1730633213"]:
 files+=sorted((OUT/uid).glob("*.json"))
print("files",len(files),flush=True)
with ThreadPoolExecutor(max_workers=8) as ex:
 for n,f in enumerate(as_completed([ex.submit(work,p) for p in files]),1):
  if n%50==0:print(n,"/",len(files),f.result(),flush=True)
