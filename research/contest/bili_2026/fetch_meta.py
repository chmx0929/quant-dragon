# -*- coding: utf-8 -*-
"""补全B站视频元数据（pubdate/title/desc/duration）。"""
import requests,json,time
from pathlib import Path
K=Path(r"E:/quant-dragon/artifacts/bili_contest");d=json.loads((K/"videos_all.json").read_text(encoding="utf-8"));S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0","Referer":"https://www.bilibili.com/"})
out={}
for uid,v in d.items():
 for n,x in enumerate(v["videos"],1):
  b=x["bvid"]
  try:
   j=S.get("https://api.bilibili.com/x/web-interface/view",params={"bvid":b},timeout=15).json();data=j.get("data") or {}
   x2=dict(x);x2["uid"]=uid;x2.update({"title":data.get("title") or x.get("card"),"pubdate":data.get("pubdate"),"duration":data.get("duration"),"desc":(data.get("desc") or "")[:1000],"charging":"充电专属" in (x.get("card") or "")+x.get("text","")})
   out[b]=x2
  except Exception:pass
  time.sleep(0.25)
 (K/f"meta_{uid}.json").write_text(json.dumps([v for b,v in out.items() if v.get("uid")==uid],ensure_ascii=False,indent=1),encoding="utf-8")
 print(uid,"meta",sum(1 for v in out.values() if v.get("uid")==uid),flush=True)
