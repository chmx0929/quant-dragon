# -*- coding: utf-8 -*-
import json
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";C=A/"cross_platform_corpus"
texts=[]
for p in (C/"weibo").glob("*.json"):
 try: texts.append(json.loads(p.read_text(encoding="utf-8")).get("text",""))
 except Exception: pass
for p in (C/"zhihu").glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8"));texts.append((d.get("meta") or {}).get("question","")+"\n"+(d.get("content") or ""))
 except Exception: pass
for sub in ("bilibili_meta","bilibili_search"):
 for p in (C/sub).glob("*.json"):
  try: texts.append(json.loads(p.read_text(encoding="utf-8")).get("text",""))
  except Exception: pass
for d in ["up_batch_subs","bili_subtitles","bili_subtitles_95391373","bili_subtitles_3546929266952873"]:
 for p in (A/d).glob("*.json"):
  try:
   x=json.loads(p.read_text(encoding="utf-8"))
   body=x.get("body") or ""
   if isinstance(body,list): body=" ".join(str(y.get("content") or "") for y in body)
   texts.append((x.get("title") or "")+"\n"+str(body))
  except Exception: pass
terms=["龙头","情绪周期","集合竞价","一进二","首板","倍量","量价","回马枪","弱转强","打板","低吸","复盘","游资","连板","退潮","冰点","空间板","补涨","分时","承接","止损","仓位","炸板","反包","核按钮","分歧","一致"]
cnt={t:0 for t in terms}
for x in texts:
 for t in terms:
  if t in x: cnt[t]+=1
out={"docs":len(texts),"counts":{k:v for k,v in sorted(cnt.items(),key=lambda kv:-kv[1])}}
(C/"keyword_stats.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(out,ensure_ascii=False,indent=1))
