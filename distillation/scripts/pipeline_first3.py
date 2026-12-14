# -*- coding: utf-8 -*-
"""全量抓取两位UP视频的元数据、字幕/ASR、视频抽帧OCR。只读归档，不改P01。"""
import json, re, io, subprocess, tempfile, hashlib, time, sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import numpy as np
from PIL import Image
import imageio_ffmpeg
from rapidocr_onnxruntime import RapidOCR
R=Path(r"E:/quant-dragon"); A=R/"artifacts"; OUT=A/"up_video_full_20261214"; OUT.mkdir(exist_ok=True)
LOG=OUT/"manifest.json"
COOK=A/"bili_logged_cookies.json"; KEYFILE=Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")
def key():
 t=KEYFILE.read_text(encoding="utf-8",errors="ignore");m=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',t);return m.group(1) if m else None
APIKEY=key(); FF=imageio_ffmpeg.get_ffmpeg_exe()
ENG=RapidOCR()
import threading
OCR_LOCK=threading.Lock()
def sess():
 s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.bilibili.com/"})
 for c in json.loads(COOK.read_text(encoding="utf-8")):
  s.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
 return s
S=sess(); S.get("https://www.bilibili.com/",timeout=20)
def jget(url,params=None,timeout=30):
 for n in range(3):
  try:
   r=S.get(url,params=params,timeout=timeout);j=r.json()
   if j.get("code")==0:return j
  except Exception:pass
  time.sleep(1+n)
 return {}
def text_from_sub(sub):
 body=sub.get("body") or [];return " ".join(str(x.get("content","")) for x in body if isinstance(x,dict)).strip()
def existing():
 d={}
 for p in (A/"bili_subtitles_3546929266952873").glob("*.json"):
  try:
   j=json.loads(p.read_text(encoding="utf-8"));txt=text_from_sub(j)
   if txt:d[j.get("bvid")]=txt
  except Exception:pass
 for p in (R/"research/theme_intraday/transcripts").glob("*.json"):
  try:
   j=json.loads(p.read_text(encoding="utf-8"));txt=(j.get("transcript") or "").strip()
   if txt:d[j.get("bvid")]=txt
  except Exception:pass
 return d
EX=existing();print("existing transcripts",len(EX),flush=True)
def get_view(bv):
 j=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":bv});d=j.get("data") or {};return d
def get_sub(bv,cid):
 j=jget("https://api.bilibili.com/x/player/v2",{"bvid":bv,"cid":cid});subs=((j.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
 for s in subs:
  if s.get("lan")=="ai-zh":
   u=s.get("subtitle_url") or ""
   if u.startswith("//"):u="https:"+u
   try:
    r=requests.get(u,timeout=30);j2=r.json();txt=text_from_sub(j2)
    if txt:return txt
   except Exception:pass
 return ""
def audio_asr(bv,cid,dur):
 if not APIKEY:return ""
 pj=jget("https://api.bilibili.com/x/player/playurl",{"bvid":bv,"cid":cid,"fnval":16,"qn":64});au=((pj.get("data") or {}).get("dash") or {}).get("audio") or []
 if not au:return ""
 u=au[0].get("baseUrl");r=S.get(u,headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=90);ap=Path(tempfile.gettempdir())/f"up_{hashlib.md5(bv.encode()).hexdigest()}.m4s";ap.write_bytes(r.content)
 texts=[];d=min(int(dur or 0),900)
 for st in range(0,d,60):
  w=Path(tempfile.gettempdir())/f"up_{bv}_{st}.wav"
  subprocess.run([FF,"-y","-i",str(ap),"-ss",str(st),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  if not w.exists() or w.stat().st_size<1000:continue
  try:
   rr=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {APIKEY}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=180)
   if rr.status_code==200:texts.append(rr.json().get("text",""))
  except Exception:pass
  try:w.unlink()
  except Exception:pass
 try:ap.unlink()
 except Exception:pass
 return "\n".join(texts).strip()
def get_frames(bv,cid):
 j=jget("https://api.bilibili.com/x/player/videoshot",{"bvid":bv,"cid":cid,"index":1});d=j.get("data") or {};imgs=d.get("image") or [];idxs=d.get("index") or []
 if not imgs or not isinstance(idxs,list) or not idxs:return []
 try:
  u=imgs[0];u="https:"+u if u.startswith("//") else u;r=requests.get(u,timeout=60);im=np.array(Image.open(io.BytesIO(r.content)).convert("RGB"))
 except Exception:return []
 out=[];n=len(idxs);pos=sorted(set([0,n//4,n//2,3*n//4,n-1]))
 for p in pos:
  row,col=divmod(p,int(d.get("img_x_len") or 10));x0=col*int(d.get("img_x_size") or 480);y0=row*int(d.get("img_y_size") or 270);crop=im[y0:y0+int(d.get("img_y_size") or 270),x0:x0+int(d.get("img_x_size") or 480)]
  try:
   with OCR_LOCK:
    res,_=ENG(crop)
   txt=" ".join(str(x[1]) for x in (res or []))
  except Exception:txt=""
  out.append({"t":idxs[p],"text":txt})
 return out
def process(uid,v):
 bv=v["bvid"];dest=OUT/str(uid)/f"{bv}.json";dest.parent.mkdir(parents=True,exist_ok=True)
 if dest.exists():
  try:
   d=json.loads(dest.read_text(encoding="utf-8"))
   if d.get("frames") and d.get("transcript"):return bv,"skip",d
  except Exception:pass
 d=dict(bvid=bv,uid=uid,title=v.get("title"),pubdate=v.get("pubdate"),duration=v.get("length") or v.get("duration"),url=f"https://www.bilibili.com/video/{bv}/")
 try:
  view=get_view(bv);cid=str(view.get("cid"));d["title"]=view.get("title") or d["title"];d["pubdate"]=view.get("pubdate") or d["pubdate"];d["duration"]=view.get("duration") or d["duration"]
  txt=EX.get(bv,"");src="existing" if txt else ""
  if not txt:
   txt=get_sub(bv,cid);src="subtitle" if txt else ""
  if not txt:
   txt=audio_asr(bv,cid,d.get("duration"));src="asr" if txt else "none"
  d["transcript"]=txt;d["transcript_source"]=src
  d["frames"]=get_frames(bv,cid)
  dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8")
  return bv,f"ok:{src}:chars{len(txt)}:frames{len(d['frames'])}",d
 except Exception as e:
  d["error"]=type(e).__name__;dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return bv,"ERR:"+type(e).__name__,d
items=[]
for uid,f in [("3546929266952873","bili_up_3546929266952873_videos_full.json"),("11430504","bili_up_11430504_videos_full.json")]:
 doc=json.loads((A/f).read_text(encoding="utf-8"))
 for v in doc["videos"]:items.append((uid,v))
print("queue",len(items),"key",bool(APIKEY),flush=True)
with ThreadPoolExecutor(max_workers=4) as ex:
 futs=[ex.submit(process,uid,v) for uid,v in items]
 for n,f in enumerate(as_completed(futs),1):
  bv,msg,d=f.result();print(n,"/",len(items),bv,msg,flush=True)
