import json
from pathlib import Path
R=Path(r"E:/quant-dragon");C=R/"artifacts/cross_platform_corpus"
texts=[]
for sub in ["weibo","zhihu","bilibili_meta","bilibili_search"]:
 for p in (C/sub).glob("*.json"):
  try:
   d=json.loads(p.read_text(encoding="utf-8"));texts.append(d.get("text") or d.get("content") or "")
  except: pass
for d in ["up_batch_subs","bili_subtitles","bili_subtitles_95391373","bili_subtitles_3546929266952873"]:
 for p in (R/"artifacts"/d).glob("*.json"):
  try:
   x=json.loads(p.read_text(encoding="utf-8"));body=x.get("body") or ""; 
   if isinstance(body,list): body=" ".join(str(y.get("content") or "") for y in body)
   texts.append((x.get("title") or "")+" "+str(body))
  except: pass
terms=["晋级率","连板高度","炸板率","首板晋级","二板晋级","空间板","最高板","连板","炸板","换手率","量比","星期四","周四","星期一","周一","节前","情绪周期","冰点","退潮","龙头","补涨","卡位","反包","断板","首阴"]
print("docs",len(texts))
for t in terms: print(t,sum(1 for x in texts if t in x))
