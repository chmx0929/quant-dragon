# -*- coding: utf-8 -*-
import json,re,email.utils,requests,tempfile,hashlib,time
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
K=Path(r"E:/quant-dragon/artifacts/weibo_kol");a=json.loads((K/"analysis2.json").read_text(encoding="utf-8"));uids={r["uid"] for r in a["rows"] if r.get("personal")}
names=pickle=None
import pickle
R=Path(r"E:/quant-dragon");names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());n2c={}
for code,name in names.items():
 nm=str(name).strip()
 if len(nm)>=3:n2c[nm]=str(code)[:6]
urls=[]
for uid in uids:
 p=K/"posts_with_pics"/f"{uid}.json"
 if not p.exists():continue
 for x in json.loads(p.read_text(encoding="utf-8")):
  try:d=email.utils.parsedate_to_datetime(x.get("created_at") or "").strftime("%Y%m%d")
  except:continue
  if d<"20261001":continue
  for pic in (x.get("pics") or [])[:1]:
   u=pic.get("url")
   if u:urls.append((u,x.get("text") or "",x.get("name") or ""))
urls=urls[:80]
print("sample",len(urls),flush=True)
def ocr(u):
 try:
  import requests,tempfile,hashlib
  b=requests.get(u,timeout=20).content
  p=Path(tempfile.gettempdir())/("wbs_"+hashlib.md5(u.encode()).hexdigest()+".jpg");p.write_bytes(b)
  from rapidocr_onnxruntime import RapidOCR
  e=RapidOCR();res,_=e(str(p));return u," ".join(str(x[1]) for x in (res or [])).strip()
 except Exception as ex:return u,""
if __name__=="__main__":
 from concurrent.futures import ProcessPoolExecutor
 with ProcessPoolExecutor(max_workers=4) as ex:
  out=list(ex.map(ocr,[u for u,_,_ in urls]))
 hits=0
 for (u,text,name),(_,ocrtext) in zip(urls,out):
  codes=re.findall(r"(?<!\d)(?:00|30|60|68)\d{4}(?!\d)",ocrtext)
  nm=[n for n in n2c if n in ocrtext]
  if codes or nm:
   hits+=1;print("HIT",name,"codes",codes[:3],"names",nm[:3],"ocr",ocrtext[:150],flush=True)
 print("image_hits",hits,"/",len(urls),flush=True)
 (K/"ocr_sample.json").write_text(json.dumps([{"url":u,"text":t,"ocr":o} for (u,t,n),(_,o) in zip(urls,out)],ensure_ascii=False,indent=1),encoding="utf-8")
