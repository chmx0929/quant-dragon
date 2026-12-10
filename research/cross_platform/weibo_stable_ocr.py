import json,re,requests,tempfile,hashlib
from pathlib import Path
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"weibo_kol";names=__import__('pickle').loads((R/"data/live/stock_names.pkl").read_bytes());n2={str(n):str(c)[:6] for c,n in names.items() if len(str(n))>=3}
uids={"5645756008":"价值投资日志","1657765690":"老艾观察"};urls=[]
for uid,name in uids.items():
 p=K/"posts_with_pics"/f"{uid}.json"
 if p.exists():
  for x in json.loads(p.read_text(encoding="utf-8")):
   for pic in x.get("pics") or []:urls.append((name,pic.get("url"),x.get("text") or ""))
print("images",len(urls));e=RapidOCR();hits=0
for n,(name,u,text) in enumerate(urls,1):
 try:
  b=requests.get(u,timeout=20).content;p=Path(tempfile.gettempdir())/("sb_"+hashlib.md5(u.encode()).hexdigest()+".jpg");p.write_bytes(b);im=Image.open(p).convert("RGB");im.thumbnail((600,600));im.save(p)
  res,_=e(str(p));ocr=" ".join(str(x[1]) for x in (res or []))
  codes=re.findall(r"(?<!\d)(?:00|30|60|68)\d{4}(?!\d)",ocr);nm=[k for k in n2 if k in ocr]
  print(n,name,len(ocr),codes[:3],nm[:3])
  if codes or nm:hits+=1
 except Exception as ex:print("ERR",n,type(ex).__name__)
print("hits",hits,"/",len(urls))
