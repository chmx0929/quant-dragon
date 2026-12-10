# -*- coding: utf-8 -*-
"""近4天微博活跃认证博主：每帖首图OCR。"""
import json,time,hashlib,tempfile,requests,re,email.utils
from pathlib import Path
from PIL import Image
from concurrent.futures import ProcessPoolExecutor
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";CACHE=K/"recent4d_ocr.json"
try:MAP=json.loads(CACHE.read_text(encoding="utf-8"))
except Exception:MAP={}
def ocr(args):
 url,path=args
 try:
  b=requests.get(url,timeout=20).content
  raw=Path(tempfile.gettempdir())/("r4_"+hashlib.md5(url.encode()).hexdigest()+".jpg");raw.write_bytes(b)
  im=Image.open(raw).convert("RGB");im.thumbnail((600,600));s=raw.with_name(raw.stem+"_s.jpg");im.save(s)
  from rapidocr_onnxruntime import RapidOCR
  e=RapidOCR();res,_=e(str(s));txt=" ".join(str(x[1]) for x in (res or [])).strip()
  return url,txt
 except Exception:return url,""
if __name__=="__main__":
 data=[b for b in json.loads((K/"verified_active.json").read_text(encoding="utf-8")) if b.get("active")];P=K/"verified_posts";urls=[]
 for b in data:
  p=P/f"{b['uid']}.json";ps=json.loads(p.read_text(encoding="utf-8")) if p.exists() else (b.get("posts") or [])
  seen=set()
  for x in ps:
   try:d=email.utils.parsedate_to_datetime(x.get("created_at") or "").strftime("%Y%m%d")
   except:continue
   if d<"20261207":continue
   for u in (x.get("pics") or [])[:1]:
    if isinstance(u,dict):u=u.get("url")
    if u and u not in seen:seen.add(u);urls.append((u,x.get("created_at"),x.get("text") or "",b["name"]))
 print("images",len(urls),"new",len([u for u,_,_,_ in urls if u not in MAP]),flush=True)
 jobs=[x[0] for x in urls if x[0] not in MAP]
 with ProcessPoolExecutor(max_workers=8) as ex:
  for n,(u,t) in enumerate(ex.map(ocr,[(u,None) for u in jobs]),1):
   MAP[u]=t
   if n%100==0:CACHE.write_text(json.dumps(MAP,ensure_ascii=False),encoding="utf-8");print("ocr",n,"/",len(jobs),flush=True)
 CACHE.write_text(json.dumps(MAP,ensure_ascii=False),encoding="utf-8")
 (K/"recent4d_ocr_meta.json").write_text(json.dumps([{"url":u,"created":c,"text":t[:300],"blogger":b,"ocr":MAP.get(u,"")} for u,c,t,b in urls],ensure_ascii=False,indent=1),encoding="utf-8")
 print("DONE",len(MAP),flush=True)
