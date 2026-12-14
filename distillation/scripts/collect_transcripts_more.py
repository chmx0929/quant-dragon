# -*- coding: utf-8 -*-
"""后台补齐三位新增UP的文本：wbi字幕优先，缺失用ASR；可断点续跑。"""
import json,re,subprocess,tempfile,hashlib,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,imageio_ffmpeg
R=Path(__file__).resolve().parents[2];D=R/"distillation";OUT=D/"data/videos";A=R/"artifacts";COOK=A/"bili_logged_cookies.json";KF=Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")
KEY=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',KF.read_text(encoding="utf-8",errors="ignore")).group(1);FF=imageio_ffmpeg.get_ffmpeg_exe()
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
for c in json.loads(COOK.read_text(encoding="utf-8")):S.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
def jget(u,p=None):
 for n in range(3):
  try:
   j=S.get(u,params=p,timeout=25).json()
   if j.get("code")==0:return j
  except Exception:pass
  time.sleep(1+n)
 return {}
def asr(bv,dur):
 v=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":bv}).get("data") or {};pj=jget("https://api.bilibili.com/x/player/playurl",{"bvid":bv,"cid":str(v.get("cid")),"fnval":16,"qn":64});au=((pj.get("data") or {}).get("dash") or {}).get("audio") or []
 if not au:return ""
 r=None
 for a in range(3):
  try:
   r=S.get(au[0]["baseUrl"],headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=90);r.raise_for_status();break
  except Exception:r=None;time.sleep(2)
 if r is None:return ""
 ap=Path(tempfile.gettempdir())/f"x3_{hashlib.md5(bv.encode()).hexdigest()}.m4s";ap.write_bytes(r.content);texts=[]
 for st in range(0,min(int(dur or 0),900),60):
  w=Path(tempfile.gettempdir())/f"x3_{bv}_{st}.wav";subprocess.run([FF,"-y","-i",str(ap),"-ss",str(st),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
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
EX={}
for p in (A/"bili_contest/transcripts").glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8"));t=(d.get("transcript") or "").strip()
  if t:EX[d.get("bvid")]=t
 except Exception:pass
for p in (A/"bili_subtitles_95391373").glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8"));t=" ".join(str(x.get("content","")) for x in (d.get("body") or []) if isinstance(x,dict)).strip()
  if t:EX.setdefault(d.get("bvid"),t)
 except Exception:pass
SUBS={"gulin":json.loads((D/"data/subtitles/subs_wbi_gulin.json").read_text(encoding="utf-8")),"taoge":json.loads((D/"data/subtitles/subs_wbi_taoge.json").read_text(encoding="utf-8")),"chenxiaoqun":json.loads((D/"data/subtitles/subs_wbi_chenxiaoqun.json").read_text(encoding="utf-8"))};UIDMAP={"gulin":"1124741569","taoge":"625315686","chenxiaoqun":"95391373"}
def process(name,v):
 uid=UIDMAP[name];bv=v["bvid"];dest=OUT/uid/f"{bv}.json";dest.parent.mkdir(parents=True,exist_ok=True);old={}
 if dest.exists():
  try:old=json.loads(dest.read_text(encoding="utf-8"))
  except Exception:old={}
 if old.get("transcript"):return bv,"skip:"+old.get("transcript_source","")
 d=dict(bvid=bv,uid=uid,title=v.get("title"),pubdate=v.get("created"),duration=v.get("length"),url=f"https://www.bilibili.com/video/{bv}/",frames=old.get("frames") or [])
 try:
  view=jget("https://api.bilibili.com/x/web-interface/view",{"bvid":bv}).get("data") or {};d["title"]=view.get("title") or d["title"];d["pubdate"]=view.get("pubdate") or d["pubdate"];d["duration"]=view.get("duration") or d["duration"]
  txt="";src=""
  if name=="chenxiaoqun" and EX.get(bv):txt=EX[bv];src="existing"
  if not txt and SUBS[name].get(bv,{}).get("transcript"):txt=SUBS[name][bv]["transcript"];src="subtitle"
  if not txt:
   txt=asr(bv,d.get("duration"));src="asr" if txt else "none"
  d["transcript"]=txt;d["transcript_source"]=src;dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return bv,f"ok:{src}:{len(txt)}"
 except Exception as e:
  d["error"]=type(e).__name__;dest.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return bv,"ERR:"+type(e).__name__
for name in ["gulin","chenxiaoqun","taoge"]:
 items=json.loads((D/f"data/lists/bili_up_{UIDMAP[name]}_videos_full.json").read_text(encoding="utf-8"))["videos"];print("start",name,len(items),flush=True)
 with ThreadPoolExecutor(max_workers=10) as ex:
  for n,f in enumerate(as_completed([ex.submit(process,name,v) for v in items]),1):
   bv,msg=f.result()
   if n%25==0 or "ERR" in msg or "asr" in msg:print(name,n,"/",len(items),bv,msg,flush=True)
 print("done",name,flush=True)
