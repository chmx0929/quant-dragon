# -*- coding: utf-8 -*-
"""知乎进一步扩容：多关键词/多页，低频增量保存。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/zhihu";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://www.zhihu.com/","Accept":"application/json"})
for c in json.loads((A/"zhihu_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
S.headers["x-xsrftoken"]=S.cookies.get("_xsrf") or ""
queries=["龙头战法","情绪周期","集合竞价","一进二","首板 涨停","倍量","量价关系","涨停回踩","低吸战法","短线复盘","游资心法","交易系统","涨停 回马枪","弱转强","分歧 转一致","连板 梯队","竞价 弱转强","尾盘 买入","半路 打板","情绪 冰点","空间板","妖股 战法","退潮期","卡位 补涨","分时 承接","量比 选股","龙头 首阴","断板 反包","炸板 反包","首阴 反包","核按钮 低吸","地天板","打板 纪律","仓位 管理","止损 纪律","主线 题材","板块 轮动","复盘 方法","趋势 交易","均线 战法","大盘 20日线","尾盘30分钟","集合竞价 形态","龙头 补涨","高标 反包","退潮 低吸","冰点 试错","题材 发酵","首板 低吸","二板 接力","三板 晋级","连板 卡位","高标 分歧","分支 龙头","板块 卡位","超跌 反包","超跌 涨停","首板 半路","半路 首板","打板 复盘"]
seen=set()
for p in OUT.glob("*.json"):
 try: seen.add(str(json.loads(p.read_text(encoding="utf-8")).get("meta",{}).get("id") or json.loads(p.read_text(encoding="utf-8")).get("id") or ""))
 except: pass
print("existing",len(seen),flush=True)
saved=0
for qi,q in enumerate(queries):
 for page in range(5):
  try:
   r=S.get("https://www.zhihu.com/api/v4/search_v3",params={"t":"general","q":q,"correction":1,"offset":page*20,"limit":20},timeout=15)
   if r.status_code!=200:
    print("HTTP",r.status_code,"at",qi,page,flush=True);time.sleep(2);continue
   j=r.json()
  except Exception: time.sleep(1);continue
  for x in j.get("data") or []:
   o=x.get("object") or {};typ=o.get("type")
   if typ not in ("answer","article"): continue
   oid=str(o.get("id") or "")
   if not oid or oid in seen: continue
   content=o.get("content") or "";content=re.sub(r"<[^>]+>","\n",content);content=html.unescape(content);content=re.sub(r"\n{3,}","\n\n",content).strip()
   if len(content)<120: content=str(o.get("excerpt") or "")
   if len(content)<80: continue
   qq=o.get("question") if isinstance(o.get("question"),dict) else {}
   meta={"platform":"zhihu","type":typ,"id":oid,"question":qq.get("name") or "","title":o.get("title") or "","author":(o.get("author") or {}).get("name"),"created":o.get("created_time"),"votes":o.get("voteup_count") or 0,"query":q,"url":o.get("url") or ""}
   (OUT/f"zhihu_{typ}_{oid}.json").write_text(json.dumps({"meta":meta,"content":content},ensure_ascii=False,indent=1),encoding="utf-8")
   seen.add(oid);saved+=1
  time.sleep(0.7)
 print("q",qi+1,"saved",saved,"total",len(seen),flush=True)
 if saved>=1800: break
json.dump({"queries":queries,"saved":saved,"total":len(seen)},open(A/"cross_platform_corpus/zhihu_expand_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",saved,len(seen),flush=True)
