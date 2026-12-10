# -*- coding: utf-8 -*-
"""回补个人博主1-2个月帖子图片OCR。"""
import json,re,hashlib,tempfile,requests
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
K=Path(r"E:/quant-dragon/artifacts/weibo_kol");CACHE=K/"ocr_hist_cache.json"
try: CMAP=json.loads(CACHE.read_text(encoding="utf-8"))
except Exception: CMAP={}
_ENGINE=None
def ocr_one(url):
 try:
  b=requests.get(url,timeout=20).content
  if not b:return url,""
  p=Path(tempfile.gettempdir())/("wb_"+hashlib.md5(url.encode()).hexdigest()+".jpg");p.write_bytes(b)
  from rapidocr_onnxruntime import RapidOCR
  global _ENGINE
  if _ENGINE is None:_ENGINE=RapidOCR()
  res,_=_ENGINE(str(p))
  return url," ".join(str(x[1]) for x in (res or [])).strip()
 except Exception:return url,""
if __name__=="__main__":
 a=json.loads((K/"analysis2.json").read_text(encoding="utf-8"));uids={r["uid"] for r in a["rows"] if r.get("personal")}
 jobs=[];post_index={}
 for uid in uids:
  p=K/"posts_with_pics"/f"{uid}.json"
  if not p.exists():continue
  ps=json.loads(p.read_text(encoding="utf-8"))
  for i,x in enumerate(ps):
   for j,pic in enumerate(x.get("pics") or []):
    u=pic.get("url")
    if u and u not in CMAP:jobs.append(u)
    if u:post_index.setdefault((uid,i),[]).append(u)
 print("uids",len(uids),"posts",len(post_index),"new images",len(jobs),flush=True)
 with ProcessPoolExecutor(max_workers=4) as ex:
  for n,(u,t) in enumerate(ex.map(ocr_one,jobs),1):
   CMAP[u]=t
   if n%100==0:
    CACHE.write_text(json.dumps(CMAP,ensure_ascii=False),encoding="utf-8");print("ocr",n,"/",len(jobs),flush=True)
 CACHE.write_text(json.dumps(CMAP,ensure_ascii=False),encoding="utf-8")
 out=K/"posts_ocr";out.mkdir(exist_ok=True)
 for uid in uids:
  p=K/"posts_with_pics"/f"{uid}.json"
  if not p.exists():continue
  ps=json.loads(p.read_text(encoding="utf-8"))
  for i,x in enumerate(ps):
   texts=[CMAP.get(u,"") for u in post_index.get((uid,i),[])]
   x["ocr_text"]=" ".join(t for t in texts if t)
   x["text_full"]=(x.get("text") or "")+" "+(x.get("ocr_text") or "")
  (out/f"{uid}.json").write_text(json.dumps(ps,ensure_ascii=False,indent=1),encoding="utf-8")
 print("DONE",len(jobs),flush=True)
