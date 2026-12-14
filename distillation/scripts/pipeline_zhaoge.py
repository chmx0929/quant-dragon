# -*- coding: utf-8 -*-
import json,re,io,subprocess,tempfile,hashlib,time,threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,numpy as np
from PIL import Image
import imageio_ffmpeg
from rapidocr_onnxruntime import RapidOCR
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"up_video_full_20261214";UID="1593359860";COOK=A/"bili_logged_cookies.json";KF=Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")
t=KF.read_text(encoding="utf-8",errors="ignore");m=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',t);KEY=m.group(1) if m else None;FF=imageio_ffmpeg.get_ffmpeg_exe();ENG=RapidOCR();LOCK=threading.Lock()
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.bilibili.com/"})
for c in json.loads(COOK.read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
EX={bv:(v.get("transcript") or "") for bv,v in json.loads((A/"zhaoge_subtitles.json").read_text(encoding="utf-8")).items()}
def jget(u,p=None):
 for n in range(3):
  try:
   j=S.get(u,params=p,timeout=25).json()
   if j.get("code")==0:return j
  except Exception:pass
  time.sleep(1+n)
 return {}
def asr(bv,dur):
 pj=jget("https://api.bilibili.com/x/player/playurl",{"bvid":bv,"cid":str(VIEW(bv).get("cid")),"fnval":16,"qn":64});au=((pj.get("data") or {}).get("dash") or {}).get("audio") or []
 if not au:return ""
 r=S.get(au[0]["baseUrl"],headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=90);ap=Path(tempfile.gettempdir())/f"z_{hashlib.md5(bv.encode()).hexdigest()}.m4s";ap.write_bytes(r.content);texts=[]
 for st in range(0,min(int(dur or 0),900),60):
  w=Path(tempfile.gettempdir())/f"z_{bv}_{st}.wav";subprocess.run([FF,"-y","-i",str(ap),"-ss",str(st),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  if not w.exists() or w.stat().st_size<1000:continue
  try:
   rr=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {KEY}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=180)
   if rr.status_code==200:texts.append(rr.json().get("text",""))
  except Exception:pass
  try:w.unlink()
  except Exception:pass
 try:ap.unlink()
 except Exception:pass
 return "\n".join(texts).strip()
def VIEW(bv):
 d=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":bv}).get("data") or {};return d
def frames(bv,cid):
 j=jget("https://api.bilibili.com/x/player/videoshot",{"bvid":bv,"cid":cid,"index":1});d=j.get("data") or {};imgs=d.get("image") or [];idxs=d.get("index") or []
 if not imgs or not isinstance(idxs,list) or not idxs:return []
 try:
  u=imgs[0];u="https:"+u if u.startswith("//") else u;r=requests.get(u,timeout=60);im=np.array(Image.open(io.BytesIO(r.content)).convert("RGB"))
 except Exception:return []
 out=[];n=len(idxs);pos=sorted(set([0,n//4,n//2,3*n//4,n-1]))
 for p in pos:
  row,col=divmod(p,int(d.get("img_x_len") or 10));crop=im[row*int(d.get("img_y_size") or 270):(row+1)*int(d.get("img_y_size") or 270),col*int(d.get("img_x_size") or 480):(col+1)*int(d.get("img_x_size") or 480)]
  try:
   with LOCK:res,_=ENG(crop)
   txt=" ".join(str(x[1]) for x in (res or []))
  except Exception:txt=""
  out.append({"t":idxs[p],"text":txt})
 return out
def process(v):
 bv=v["bvid"];dest=OUT/UID/f"{bv}.json";dest.parent.mkdir(parents=True,exist_ok=True)
 if dest.exists():
  try:
   d=json.loads(dest.read_text(encoding="utf-8"))
   if d.get("frames") and d.get("transcript"):return bv,"skip"
  except Exception:pass
 d=dict(bvid=bv,uid=UID,title=v.get("title"),pubdate=v.get("created"),duration=v.get("length"),url=f"https://www.bilibili.com/video/{bv}/")
 try:
  view=VIEW(bv);cid=str(view.get("cid"));d["title"]=view.get("title") or d["title"];d["pubdate"]=view.get("pubdate") or d["pubdate"];d["duration"]=view.get("duration") or d["duration"]
  txt=EX.get(bv,"");src="subtitle" if txt else ""
  if not txt:
   txt=asr(bv,d.get("duration"));src="asr" if txt else "none"
  d["transcript"]=txt;d["transcript_source"]=src;d["frames"]=frames(bv,cid)
  dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return bv,f"ok:{src}:{len(txt)}:{len(d['frames'])}"
 except Exception as e:
  d["error"]=type(e).__name__;dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return bv,"ERR:"+type(e).__name__
items=json.loads((A/"bili_up_1593359860_videos_full.json").read_text(encoding="utf-8"))["videos"];print("queue",len(items),"asr",sum(1 for v in items if not EX.get(v["bvid"])),flush=True)
with ThreadPoolExecutor(max_workers=12) as ex:
 for n,f in enumerate(as_completed([ex.submit(process,v) for v in items]),1):
  bv,msg=f.result()
  if n%10==0 or "ERR" in msg:print(n,"/",len(items),bv,msg,flush=True)
