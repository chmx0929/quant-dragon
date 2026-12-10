# -*- coding: utf-8 -*-
"""B站视频分析：音频ASR + 关键帧OCR + 股票/策略抽取。"""
import argparse,json,re,subprocess,tempfile,requests
from pathlib import Path
import imageio_ffmpeg,pickle
R=Path(r"E:/quant-dragon");A=R/"artifacts"
def key(): 
 import re
 t=(Path(r"C:/Users/chmx0/.dsh/.quantbox-analysis.json")).read_text(encoding="utf-8",errors="ignore")
 m=re.search(r'"apiKey"\s*:\s*"(sk-[A-Za-z0-9]+)"',t);return m.group(1) if m else None
def bvid_url(x):
 m=re.search(r"(BV[0-9A-Za-z]+)",x);return m.group(1) if m else None
def fetch_audio(bvid):
 s=requests.Session();s.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
 for line in (A/"bili_cookies.txt").read_text(encoding="utf-8",errors="replace").splitlines():
  p=line.split("\t")
  if len(p)>=7 and "bilibili.com" in p[0]:s.cookies.set(p[5],p[6],domain=p[0].lstrip("."),path=p[2] or "/")
 v=s.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":bvid},timeout=20).json();d=v.get("data") or {};cid=str(d.get("cid"))
 j=s.get("https://api.bilibili.com/x/player/playurl",params={"bvid":bvid,"cid":cid,"fnval":16,"qn":64},timeout=20).json();au=((j.get("data") or {}).get("dash") or {}).get("audio") or []
 if not au:return None,None
 u=au[0]["baseUrl"];r=s.get(bvid if False else u,headers={"Referer":f"https://www.bilibili.com/video/{bvid}/"},timeout=60)
 p=A/"_bili_audio.m4s";p.write_bytes(r.content);return p,d
def asr_chunks(audio):
 ff=imageio_ffmpeg.get_ffmpeg_exe();out=A/"_bili_asr_chunks";out.mkdir(exist_ok=True);texts=[];k=key()
 if not k:return texts
 for i,start in enumerate(range(0,360,30)):
  w=out/f"{i}.wav";subprocess.run([ff,"-y","-i",str(audio),"-ss",str(start),"-t","30","-ac","1","-ar","16000",str(w)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  if w.stat().st_size<1000:continue
  r=requests.post("https://api.deepseek.com/v1/tools/asr",headers={"Authorization":f"Bearer {k}"},files={"file":("a.wav",w.read_bytes(),"audio/wav")},timeout=180)
  if r.status_code==200:texts.append(r.json().get("text",""))
 return texts
if __name__=="__main__":
 ap=argparse.ArgumentParser();ap.add_argument("--url",required=True);ap.add_argument("--seconds",type=int,default=60);a=ap.parse_args()
 b=bvid_url(a.url);print("bvid",b)
 if not b:print("需要具体视频BVID；空间页需要B站登录");raise SystemExit(2)
 p,d=fetch_audio(b);print("audio",p.stat().st_size if p else 0)
 ts=asr_chunks(p) if p else [];txt="\n".join(ts);print("transcript_chars",len(txt));print(txt[:1200])
 (A/"bili_video_analysis.json").write_text(json.dumps({"bvid":b,"title":(d or {}).get("title"),"transcript":txt},ensure_ascii=False,indent=1),encoding="utf-8")
