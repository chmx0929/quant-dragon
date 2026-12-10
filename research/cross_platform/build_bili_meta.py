# -*- coding: utf-8 -*-
"""把B站视频标题/简介做成语料（无字幕视频也保留），并与字幕文档去重。"""
import json,re
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/bilibili_meta";OUT.mkdir(parents=True,exist_ok=True)
# 已有字幕 bvid
subs=set()
for d in ["up_batch_subs","bili_subtitles","bili_subtitles_95391373","bili_subtitles_3546929266952873"]:
 p=A/d
 if p.exists():
  for f in p.glob("*.json"): subs.add(f.stem)
# 视频列表
vids={}
def add(x,up="",src=""):
 b=str(x.get("bvid") or "")
 if not b or b in vids: return
 title=str(x.get("title") or "").strip();desc=str(x.get("description") or "").strip()
 if len(title)<6 and len(desc)<20: return
 vids[b]={"platform":"bilibili","type":"meta","id":b,"title":title,"up":up,"created":x.get("created"),
          "text":(title+"\n"+desc).strip(),"url":"https://www.bilibili.com/video/"+b,"source_list":src}
for f in [A/"bili_all_videos.json"]:
 if f.exists():
  try:
   d=json.loads(f.read_text(encoding="utf-8"))
   if isinstance(d,list):
    for x in d: add(x)
  except Exception: pass
for f in A.glob("bili_up_*_videos.json"):
 try:
  d=json.loads(f.read_text(encoding="utf-8"))
  if isinstance(d,list):
   for x in d: add(x,src=f.name)
 except Exception: pass
for f in (A/"up_batch").glob("*.json"):
 try:
  d=json.loads(f.read_text(encoding="utf-8"))
  up=d.get("name") or ""
  for x in d.get("videos") or []: add(x,up=up,src=f.name)
 except Exception: pass
new=[];dup=0
for b,x in vids.items():
 if b in subs: dup+=1; continue
 (OUT/f"bili_{b}.json").write_text(json.dumps(x,ensure_ascii=False,indent=1),encoding="utf-8");new.append(b)
json.dump({"videos":len(vids),"subtitle_bvid":len(subs),"meta_saved":len(new),"meta_duplicated":dup},open(A/"cross_platform_corpus/bilibili_meta_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("videos",len(vids),"subs",len(subs),"new",len(new),"dup",dup)
