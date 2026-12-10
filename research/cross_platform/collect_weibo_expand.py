# -*- coding: utf-8 -*-
"""微博进一步扩容：100+关键词、多页，增量保存。"""
import requests,json,time,re,html
from pathlib import Path
R=Path(r"E:/quant-dragon");A=R/"artifacts";OUT=A/"cross_platform_corpus/weibo";OUT.mkdir(parents=True,exist_ok=True)
S=requests.Session();S.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36","Referer":"https://m.weibo.cn/"})
for c in json.loads((A/"weibo_cookies.json").read_text(encoding="utf-8")): S.cookies.set(c.get("name"),c.get("value"),domain=c.get("domain"),path=c.get("path","/"))
queries=[
"集合竞价 选股","集合竞价 涨停","集合竞价 弱转强","集合竞价 抢筹","首板 战法","首板 涨停","首板 选股","首板 接力","龙头 首阴","龙头战法","龙头 分歧","龙头 补涨","情绪周期 短线","情绪周期 悟道","情绪周期 冰点","弱转强 反包","弱转强 短线","弱转强 选股","涨停 回马枪","涨停 回踩","一进二 接力","一进二 打板","连板 高度","连板 梯队","断板 反包","低吸 战法","低吸 龙头","低吸 核按钮","半路 打板","半路 追涨","尾盘 买股","尾盘 抢筹","尾盘 选股","尾盘 套利","竞价 量比","分时 承接","分时 买点","板块 轮动","主线 题材","游资 手法","游资 心法","短线 复盘","短线 题材","仓位 管理","止损 纪律","量价 背离","量价 关系","缩量 回踩","放量 突破","突破 回踩","涨停 复制","打板 经验","打板 纪律","股票 心法","A股 短线","情绪 冰点","退潮 期","空间板","补涨 龙","卡位 龙头","换手 板","烂板 弱转强","炸板 反包","首阴 反包","分歧 转一致","加速 一致","大长腿","地天板","天地板","核按钮","反核","低吸 核按钮","半路 追涨","打板 纪律","复盘 方法","交易 系统","趋势 交易","均线 战法","20日线 选股","60日线 选股","大盘 均线","指数 择时","情绪 周期 龙头","题材 发酵","首板 低吸","首板 半路","二板 接力","三板 晋级","连板 卡位","高标 分歧","高标 反包","补涨 首板","退潮 低吸","冰点 试错","主线 龙头","分支 龙头","板块 卡位","龙头 卡位","妖股 战法","妖股 低吸","超跌 反包","超跌 涨停","断板 反包","炸板 低吸"]
# 兼容用空格分隔的查询，压缩到100+
queries=queries[:110]
seen={}
for p in OUT.glob("*.json"):
 try:
  d=json.loads(p.read_text(encoding="utf-8"));seen[str(d.get("id"))]=d
 except: pass
print("existing",len(seen),flush=True)
new=0
for qi,q in enumerate(queries):
 for page in range(1,9):
  try:
   j=S.get("https://m.weibo.cn/api/container/getIndex",params={"containerid":f"100103type=1&q={q}","page":page},timeout=15).json()
  except Exception: break
  cards=(j.get("data") or {}).get("cards") or []
  if not cards: break
  for c in cards:
   for mb in (c.get("card_group") or [c]):
    m=mb.get("mblog") or {};mid=str(m.get("id") or mb.get("id") or "")
    if not mid or mid in seen: continue
    text=re.sub(r"<[^>]+>"," ",m.get("text") or "");text=html.unescape(text);text=re.sub(r"\s+"," ",text).strip()
    if len(text)<40: continue
    if not any(k in text for k in ("涨停","龙头","股票","板块","首板","低吸","情绪","打板","短线","复盘","量价","竞价","仓位","止损","连板","游资","弱转强","回马枪","交易","题材","反包","炸板")): continue
    d={"platform":"weibo","id":mid,"bid":m.get("bid"),"user":(m.get("user") or {}).get("screen_name"),"created":m.get("created_at"),"reposts":m.get("reposts_count") or 0,"comments":m.get("comments_count") or 0,"attitudes":m.get("attitudes_count") or 0,"text":text,"url":"https://m.weibo.cn/detail/"+mid,"query":q}
    seen[mid]=d;(OUT/f"weibo_{mid}.json").write_text(json.dumps(d,ensure_ascii=False,indent=1),encoding="utf-8");new+=1
  time.sleep(0.3)
 print("q",qi+1,"new",new,"total",len(seen),flush=True)
json.dump({"queries":queries,"total":len(seen),"new":new},open(A/"cross_platform_corpus/weibo_expand_status.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("DONE",len(seen),new,flush=True)
