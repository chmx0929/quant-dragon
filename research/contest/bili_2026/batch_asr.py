# -*- coding: utf-8 -*-
"""批量B站公开视频ASR：BVID -> audio -> 30s wav -> DeepSeek ASR -> transcript."""
import json,re,time,requests,subprocess,tempfile,hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import imageio_ffmpeg
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"bili_contest";T=K/"transcripts";T.mkdir(exist_ok=True)
d=json.loads((K/"videos_all.json").read_text(encoding="utf-8"))
meta={}
for uid in d:
 p=K/f"meta_{uid}.json"
 if p.exists():
  for x in json.loads(p.read_text(encoding="utf-8")):meta[x["bvid"]]=x
# key
key=None
t=(Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")).read_text(encoding="utf-8",errors="ignore");m=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',t);key=m.group(1) if m else None
ff=imageio_ffmpeg.get_ffmpeg_exe()
def sess():
 s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.bilibili.com/"})
 for line in (A/"bili_cookies.txt").read_text(encoding="utf-8",errors="replace").splitlines():
  p=line.split("\t")
  if len(p)>=7 and "bilibili.com" in p[0]:s.cookies.set(p[5],p[6],domain=p[0].lstrip("."),path=p[2] or "/")
 return s
def transcribe(v):
 bv=v["bvid"];out=T/f"{bv}.json"
 if out.exists():return bv,"skip"
 try:
  s=sess();j=s.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":bv},timeout=15).json()
  if j.get("code")!=0:return bv,"view_fail"
  data=j["data"];cid=str(data["cid"])
  pj=s.get("https://api.bilibili.com/x/player/playurl",params={"bvid":bv,"cid":cid,"fnval":16,"qn":64},timeout=15).json()
  au=((pj.get("data") or {}).get("dash") or {}).get("audio") or []
  if not au:return bv,"no_audio"
  u=au[0]["baseUrl"];r=s.get(u,headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=60)
  ap=Path(tempfile.gettempdir())/f"bili_{hashlib.md5(bv.encode()).hexdigest()}.m4s";ap.write_bytes(r.content)
  dur=min(int(data.get("duration") or 0),900);texts=[]
  for start in range(0,dur,60):
   w=Path(tempfile.gettempdir())/f"bili_{bv}_{start}.wav"
   subprocess.run([ff,"-y","-i",str(ap),"-ss",str(start),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   if not w.exists() or w.stat().st_size<1000:continue
   rr=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {key}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=120)
   if rr.status_code==200:texts.append(rr.json().get("text",""))
   try:w.unlink()
   except:pass
  txt="\n".join(texts).strip()
  out.write_text(json.dumps({"bvid":bv,"title":data.get("title"),"pubdate":data.get("pubdate"),"duration":data.get("duration"),"transcript":txt},ensure_ascii=False,indent=1),encoding="utf-8")
  try:ap.unlink()
  except:pass
  return bv,f"ok:{len(txt)}"
 except Exception as e:return bv,"ERR:"+type(e).__name__
items=[]
for uid in sorted(d, key=lambda u: 0 if u=='95391373' else 1):
 v=d[uid]
 for x in v["videos"]:
  if "充电专属" in (x.get("card") or "")+x.get("text",""):continue
  items.append(x)
print("queue",len(items),"key",bool(key),flush=True)
with ThreadPoolExecutor(max_workers=8) as ex:
 futs=[ex.submit(transcribe,x) for x in items]
 for n,f in enumerate(as_completed(futs),1):
  bv,msg=f.result();print(n,"/",len(items),bv,msg,flush=True)