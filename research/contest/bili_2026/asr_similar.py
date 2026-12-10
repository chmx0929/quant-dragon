# -*- coding: utf-8 -*-
import json,re,requests,subprocess,tempfile,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import imageio_ffmpeg
R=Path(r"E:/quant-dragon");A=R/"artifacts";K=A/"bili_contest";T=K/"transcripts";T.mkdir(exist_ok=True)
d=json.loads((K/"similar_candidates.json").read_text(encoding="utf-8"))
items=[]
for a in d:
 for v in a["videos"]:items.append({**v,"author":a["name"],"mid":a["mid"]})
key=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',(Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")).read_text(encoding="utf-8",errors="ignore")).group(1)
ff=imageio_ffmpeg.get_ffmpeg_exe()
def job(v):
 bv=v["bvid"];out=T/f"{bv}.json"
 if out.exists():return bv,"skip"
 try:
  s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
  for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):s.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
  j=s.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":bv},timeout=15).json()
  if j.get("code")!=0:return bv,"view "+str(j.get("code"))
  data=j["data"];cid=str(data["cid"]);pj=s.get("https://api.bilibili.com/x/player/playurl",params={"bvid":bv,"cid":cid,"fnval":16,"qn":64},timeout=15).json();au=((pj.get("data") or {}).get("dash") or {}).get("audio") or []
  if not au:return bv,"noaudio"
  r=s.get(au[0]["baseUrl"],headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=60);ap=Path(tempfile.gettempdir())/f"sim_{bv}.m4s";ap.write_bytes(r.content)
  dur=min(int(data.get("duration") or 0),600);texts=[]
  for start in range(0,dur,60):
   w=Path(tempfile.gettempdir())/f"sim_{bv}_{start}.wav";subprocess.run([ff,"-y","-i",str(ap),"-ss",str(start),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   if not w.exists() or w.stat().st_size<1000:continue
   rr=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {key}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=120)
   if rr.status_code==200:texts.append(rr.json().get("text",""))
  out.write_text(json.dumps({"bvid":bv,"title":data.get("title"),"pubdate":data.get("pubdate"),"duration":data.get("duration"),"author":v.get("author"),"transcript":"\n".join(texts)},ensure_ascii=False,indent=1),encoding="utf-8")
  return bv,"ok"
 except Exception as e:return bv,"ERR "+type(e).__name__
print("queue",len(items),flush=True)
with ThreadPoolExecutor(max_workers=6) as ex:
 for n,f in enumerate(as_completed([ex.submit(job,x) for x in items]),1):
  bv,msg=f.result();print(n,"/",len(items),bv,msg,flush=True)
