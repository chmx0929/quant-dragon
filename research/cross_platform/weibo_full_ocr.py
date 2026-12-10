# -*- coding: utf-8 -*-
"""全量微博图片OCR（8线程，缩放到600px）。"""
import json,time,hashlib,tempfile,requests,re
from pathlib import Path
from PIL import Image
from concurrent.futures import ProcessPoolExecutor
A=Path(r"E:/quant-dragon/artifacts");K=A/"weibo_kol";CACHE=K/"ocr_full_cache.json"
try:MAP=json.loads(CACHE.read_text(encoding="utf-8"))
except Exception:MAP={}
def ocr_one(args):
 url,path=args
 try:
  b=requests.get(url,timeout=20).content
  raw=Path(tempfile.gettempdir())/("wbf_"+hashlib.md5(url.encode()).hexdigest()+".jpg");raw.write_bytes(b)
  im=Image.open(raw).convert("RGB");im.thumbnail((600,600));small=raw.with_name(raw.stem+"_s.jpg");im.save(small)
  from rapidocr_onnxruntime import RapidOCR
  e=RapidOCR();res,_=e(str(small))
  txt=" ".join(str(x[1]) for x in (res or [])).strip()
  try:raw.unlink();small.unlink()
  except Exception:pass
  return url,txt
 except Exception:return url,""
if __name__=="__main__":
 urls=[]
 for p in (K/"posts_with_pics").glob("*.json"):
  for x in json.loads(p.read_text(encoding="utf-8")):
   for pic in x.get("pics") or []:
    u=pic.get("url")
    if u:urls.append(u)
 urls=list(dict.fromkeys(urls));jobs=[u for u in urls if u not in MAP]
 print("urls",len(urls),"new",len(jobs),flush=True)
 with ProcessPoolExecutor(max_workers=8) as ex:
  for n,(u,t) in enumerate(ex.map(ocr_one,[(u,None) for u in jobs]),1):
   MAP[u]=t
   if n%100==0:
    CACHE.write_text(json.dumps(MAP,ensure_ascii=False),encoding="utf-8");print("ocr",n,"/",len(jobs),flush=True)
 CACHE.write_text(json.dumps(MAP,ensure_ascii=False),encoding="utf-8")
 print("DONE",len(MAP),flush=True)
