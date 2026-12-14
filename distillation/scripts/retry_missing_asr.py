import json,re,subprocess,tempfile,hashlib,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,imageio_ffmpeg
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"up_video_full_20261214";COOK=A/"bili_logged_cookies.json";KF=Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")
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
 ap=Path(tempfile.gettempdir())/f"m3_{hashlib.md5(bv.encode()).hexdigest()}.m4s";ap.write_bytes(r.content);texts=[]
 for st in range(0,min(int(dur or 0),900),60):
  w=Path(tempfile.gettempdir())/f"m3_{bv}_{st}.wav";subprocess.run([FF,"-y","-i",str(ap),"-ss",str(st),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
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
def work(p):
 d=json.loads(p.read_text(encoding="utf-8"));txt=asr(d["bvid"],d.get("duration"));d["transcript"]=txt;d["transcript_source"]="asr" if txt else "none";p.write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");return d["bvid"],len(txt)
miss=[]
for uid in ["3706972811561025","471949556","3706966528494365"]:
 for p in (OUT/uid).glob("*.json"):
  d=json.loads(p.read_text(encoding="utf-8"))
  if not d.get("transcript"):miss.append(p)
print("miss",len(miss),flush=True)
with ThreadPoolExecutor(max_workers=10) as ex:
 for n,f in enumerate(as_completed([ex.submit(work,p) for p in miss]),1):
  print(n,f.result(),flush=True)
