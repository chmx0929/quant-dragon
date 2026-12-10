# -*- coding: utf-8 -*-
import json
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts"
terms=["龙头","情绪周期","集合竞价","一进二","首板","倍量","量价","回马枪","弱转强","打板","低吸","复盘","游资","连板","退潮","冰点","空间板","补涨","分时","承接","止损","仓位"]
files=[]
for sub in ["weibo_corpus","zhihu_corpus"]:
 p=A/sub
 if p.exists(): files += list(p.glob("*.txt"))
# bili subtitles dirs
for p in A.glob("bili_subtitles_*"):
 files += list(p.rglob("*.txt"))
print("docs",len(files))
cnt={t:0 for t in terms}
for f in files:
 try: x=f.read_text(encoding="utf-8",errors="ignore")
 except Exception: continue
 for t in terms:
  if t in x: cnt[t]+=1
print(json.dumps({k:v for k,v in sorted(cnt.items(),key=lambda kv:-kv[1])},ensure_ascii=False,indent=1))
