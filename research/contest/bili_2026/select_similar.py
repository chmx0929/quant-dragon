# -*- coding: utf-8 -*-
import json,re
from pathlib import Path
K=Path(r"E:/quant-dragon/artifacts/bili_contest");d=json.loads((K/"similar_up_scan.json").read_text(encoding="utf-8"));vmap={v["bvid"]:v for v in d["videos"]}
rows=[]
for a in d["authors"]:
 if len(a["videos"])<3:continue
 nm=a["name"]
 if not any(k in nm for k in ["复盘","游资","股","财","ETF","量化","投资","板","趋势"]):continue
 vids=[vmap[b] for b in a["videos"] if b in vmap]
 vids.sort(key=lambda x:x.get("pubdate") or 0,reverse=True)
 rows.append({"mid":a["mid"],"name":nm,"videos":vids[:3]})
rows=rows[:25]
(K/"similar_candidates.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
print("candidates",len(rows),"videos",sum(len(x["videos"]) for x in rows))
for x in rows[:15]:print(x["mid"],x["name"],[v["title"][:35] for v in x["videos"]])
