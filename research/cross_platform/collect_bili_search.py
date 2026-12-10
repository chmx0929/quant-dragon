# -*- coding: utf-8 -*-
"""B站搜索视频元数据扩容：标题/简介/UP，去重后补语料。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/bilibili_search";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://search.bilibili.com/"})
for line in (A/"bili_cookies.txt").read_text(encoding="utf-8").splitlines():
 if not line or line.startswith("#"): continue
 p=line.split("\t")
 if len(p)>=7: S.cookies.set(p[5],p[6],domain=p[0],path=p[2])
S.get("https://www.bilibili.com/",timeout=20)
queries=["龙头战法","情绪周期","集合竞价","一进二","首板","倍量","量价关系","涨停回踩","低吸战法","短线复盘","游资心法","交易系统","涨停回马枪","弱转强","分歧转一致","连板梯队","尾盘买股","半路打板","情绪冰点","空间板","妖股战法","退潮期","卡位补涨","分时承接","量比选股","龙头首阴","断板反包","炸板反包","首阴反包","核按钮低吸","地天板","打板纪律","仓位管理","止损纪律","主线题材","板块轮动","复盘方法","趋势交易","均线战法","大盘20日线","尾盘30分钟","集合竞价形态","龙头补涨","高标反包","退潮低吸","冰点试错","题材发酵","首板低吸","二板接力","三板晋级","连板卡位","高标分歧","分支龙头","板块卡位","超跌反包","超跌涨停","首板半路","打板复盘"]
seen=set()
# 已有字幕/元数据 bvid
for d in ["up_batch_subs","bili_subtitles","bili_subtitles_95391373","bili_subtitles_3546929266952873","cross_platform_corpus/bilibili_meta"]:
 p=A/d
 if p.exists():
  for f in p.glob("*.json"): seen.add(f.stem)
new=0
for qi,q in enumerate(queries):
 for page in range(1,6):
  try:
   r=S.get("https://api.bilibili.com/x/web-interface/search/all/v2",params={"keyword":q,"page":page},timeout=15)
   if r.status_code!=200: break
   j=r.json();data=j.get("data") or {}
  except Exception: break
  vids=[]
  for res in data.get("result") or []:
   if res.get("result_type")=="video": vids=res.get("data") or []
  for v in vids:
   bvid=str(v.get("bvid") or "")
   if not bvid or bvid in seen: continue
   title=re.sub(r"<[^>]+>","",html.unescape(str(v.get("title") or ""))).strip()
   desc=re.sub(r"<[^>]+>","",html.unescape(str(v.get("description") or ""))).strip()
   if len(title)<6 and len(desc)<20: continue
   d={"platform":"bilibili","type":"search_meta","id":bvid,"title":title,"up":v.get("author"),"created":v.get("pubdate"),"text":(title+"\n"+desc).strip(),"url":"https://www.bilibili.com/video/"+bvid,"query":q}
   (OUT/f"bili_{bvid}.json").write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8")
   seen.add(bvid);new+=1
  time.sleep(0.35)
 print("q",qi+1,"new",new,flush=True)
json.dump({"queries":queries,"new":new,"total":len(seen)},open(A/"cross_platform_corpus/bilibili_search_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",new,len(seen),flush=True)
