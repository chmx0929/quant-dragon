# -*- coding: utf-8 -*-
"""批量ASR来去由心视频。"""
import json,re,requests,subprocess,tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import imageio_ffmpeg
A=Path(r"E:/quant-dragon/artifacts");P=Path(r"E:/quant-dragon/research/theme_intraday");T=P/"transcripts";T.mkdir(exist_ok=True)
vids=json.loads((P/"videos.json").read_text(encoding="utf-8"))
key=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json").read_text(encoding="utf-8",errors="ignore")).group(1)
ff=imageio_ffmpeg.get_ffmpeg_exe()
def job(v):
 bv=v["bvid"];out=T/f"{bv}.json"
 if out.exists():return bv,"skip"
 try:
  s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
  for c in json.loads((A/"bili_logged_cookies.json").read_text(encoding="utf-8")):s.cookies.set(c["name"],c["value"],domain=c.get("domain","").lstrip("."),path=c.get("path","/"))
  j=s.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":bv},timeout=20).json();d=j["data"];cid=str(d["cid"])
  p=s.get("https://api.bilibili.com/x/player/playurl",params={"bvid":bv,"cid":cid,"fnval":16,"qn":64},timeout=20).json();au=p["data"]["dash"]["audio"];au.sort(key=lambda x:x.get("bandwidth",0),reverse=True)
  r=s.get(au[0]["baseUrl"],headers={"Referer":f"https://www.bilibili.com/video/{bv}/"},timeout=90);ap=Path(tempfile.gettempdir())/f"{bv}.m4s";ap.write_bytes(r.content)
  texts=[];dur=int(d.get("duration") or 0)
  for st in range(0,dur,60):
   w=Path(tempfile.gettempdir())/f"{bv}_{st}.wav";subprocess.run([ff,"-y","-i",str(ap),"-ss",str(st),"-t","60","-ac","1","-ar","16000",str(w)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   if not w.exists():continue
   rr=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {key}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=120)
   if rr.status_code==200:texts.append(rr.json().get("text",""))
  out.write_text(json.dumps({"bvid":bv,"title":d.get("title"),"duration":dur,"pubdate":d.get("pubdate"),"transcript":"\n".join(texts)},ensure_ascii=False,indent=1),encoding="utf-8")
  return bv,"ok"
 except Exception as e:return bv,"ERR "+type(e).__name__
print("queue",len(vids),flush=True)
with ThreadPoolExecutor(max_workers=3) as ex:
 for f in as_completed([ex.submit(job,v) for v in vids]):print(f.result(),flush=True)
