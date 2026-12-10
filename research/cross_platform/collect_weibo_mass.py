# -*- coding: utf-8 -*-
"""微博大规模语料采集：多关键词、多页，去重后存 unified corpus。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/weibo";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
w=json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8"))
for c in w: S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=["集合竞价 选股","集合竞价 涨停","首板 战法","首板 涨停","龙头 首阴","龙头战法","情绪周期 短线","情绪周期 悟道","弱转强 反包","弱转强 短线","涨停 回马枪","一进二 接力","一进二 打板","连板 高度","断板 反包","低吸 战法","低吸 龙头","半路 打板","尾盘 买股","尾盘 抢筹","竞价 量比","分时 承接","板块 轮动","主线 题材","游资 手法","短线 复盘","仓位 管理","止损 纪律","量价 背离","量价 关系","缩量 回踩","突破 回踩","涨停 复制","打板 经验","股票 心法","A股 短线","情绪 冰点","退潮 期","空间板","补涨 龙","卡位 龙头","换手 板","烂板 弱转强","炸板 反包","首阴 反包","分歧 转一致","加速 一致","大长腿","地天板","天地板","核按钮","反核","低吸 核按钮","半路 追涨","打板 纪律","复盘 方法","交易 系统","趋势 交易","均线 战法"]
seen={}
# load existing
for p in (A/"weibo_corpus").glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8")); seen[str(d.get("id"))]=d
 except Exception: pass
print("existing",len(seen),flush=True)
for qi,q in enumerate(queries):
 for page in range(1,7):
  try:
   j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"100103type=1&q={q}","page":page},timeout=15).json()
  except Exception: break
  cards=(j.get("data") or {}).get("cards") or []
  if not cards: break
  for c in cards:
   for mb in (c.get("card_group") or [c]):
    m=mb.get("mblog") or {}
    if not m: continue
    mid=str(m.get("id") or mb.get("id") or "")
    if not mid or mid in seen: continue
    text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=html.unescape(text);text=re.sub(r"\s+"," ",text).strip()
    if len(text)<40: continue
    if not any(k in text for k in ("涨停","龙头","股票","板块","首板","低吸","情绪","打板","短线","复盘","量价","竞价","仓位","止损","连板","游资","弱转强","回马枪","交易")):
     continue
    seen[mid]={"platform":"weibo","id":mid,"bid":m.get("bid"),"user":(m.get("user") or {}).get("screen_name"),
      "created":m.get("created_at"),"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,
      "attitudes":m.get("attitudes_count") or 0,"text":text,"url":"https://m.weibo.cn/detail/"+mid,"query":q}
  time.sleep(0.35)
 print("q",qi+1,len(queries),"total",len(seen),flush=True)
# save all
ids=[]
for mid,d in seen.items():
 (OUT/f"weibo_{mid}.json").write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8")
 ids.append(mid)
json.dump({"platform":"weibo","queries":queries,"candidates":len(seen),"saved":len(ids)},open(A/"cross_platform_corpus/weibo_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(ids),flush=True)
