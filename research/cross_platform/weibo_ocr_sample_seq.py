# -*- coding: utf-8 -*-
import json,re,email.utils,requests,tempfile,hashlib,pickle,time
from pathlib import Path
R=Path(r"E:/quant-dragon");K=R/"artifacts/weibo_kol";a=json.loads((K/"analysis2.json").read_text(encoding="utf-8"));uids={r["uid"] for r in a["rows"] if r.get("personal")}
names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes());n2c={str(name).strip():str(code)[:6] for code,name in names.items() if len(str(name).strip())>=3}
urls=[]
for uid in uids:
 p=K/"posts_with_pics"/f"{uid}.json"
 if not p.exists():continue
 for x in json.loads(p.read_text(encoding="utf-8")):
  try:d=email.utils.parsedate_to_datetime(x.get("created_at") or "").strftime("%Y%m%d")
  except:continue
  if d<"20261001":continue
  for pic in (x.get("pics") or [])[:1]:
   if pic.get("url"):urls.append((pic["url"],x.get("text") or "",x.get("name") or ""))
urls=urls[:30]
print("sample",len(urls),flush=True)
from rapidocr_onnxruntime import RapidOCR
e=RapidOCR();hits=0;out=[]
for i,(u,text,name) in enumerate(urls,1):
 try:
  b=requests.get(u,timeout=20).content;p=Path(tempfile.gettempdir())/("wbs_"+hashlib.md5(u.encode()).hexdigest()+".jpg");p.write_bytes(b)
  res,_=e(str(p));ocr=" ".join(str(x[1]) for x in (res or [])).strip()
  codes=re.findall(r"(?<!\d)(?:00|30|60|68)\d{4}(?!\d)",ocr);nm=[n for n in n2c if n in ocr]
  if codes or nm:
   hits+=1;print("HIT",name,"codes",codes[:3],"names",nm[:3],"ocr",ocr[:120],flush=True)
  out.append({"url":u,"text":text[:200],"blogger":name,"ocr":ocr})
  print("i",i,"len",len(ocr),flush=True)
 except Exception as ex:print("ERR",i,type(ex).__name__,flush=True)
(K/"ocr_sample.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("HITS",hits,"/",len(urls),flush=True)
