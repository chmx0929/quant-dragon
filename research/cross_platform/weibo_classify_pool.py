# -*- coding: utf-8 -*-
"""从本地 bloggers.json 按名称和简介生成 personal_kol 与 watch 两组。
导入即覆盖 classified_bloggers.json，影响后续盘中扫描的订阅池。stock_score 是关键词命中数，不是准确率。"""
import json,re
from pathlib import Path
K=Path(r"E:/quant-dragon/artifacts/weibo_kol");bs=json.loads((K/"bloggers.json").read_text(encoding="utf-8"))
excl=("证券报","证券网","时报","日报","晚报","商报","财经网","新浪","凤凰","东方财富","全景","周刊","杂志","基金","资讯","证券","经济报道","新闻","央视","新华","每经","第一财经","界面","传媒","智库","研究所","卫视","网站","金融界","福布斯","网易","财经","社","视频","广播","官方","平台","数据","报","台","大学","教授","所长","主任","作家","媒体","记者","主持人","经济学家","学者","董事长","CEO","创始人","公司","机构","研究院","银行","保险","政府","协会","交易所","基金会","公益","股票","财经")
stock=("股票","股市","炒股","短线","游资","打板","涨停","交易","操盘","复盘","投资","私募","基金经理","龙头","低吸","连板","首板","情绪周期","题材","大盘","A股","实盘","牛股","妖股","游资","席位","量化")
def score(b):
 txt=b["name"]+" "+str(b.get("desc") or b.get("description") or "")
 ex=[k for k in excl if k in b["name"]]
 st=[k for k in stock if k in txt]
 return len(st),ex
out=[]
for b in bs:
 sc,ex=score(b)
 if sc>=2 and len(ex)<=1:
  out.append({**b,"stock_score":sc,"exclude_hits":ex,"class":"personal_kol" if not ex else "watch"})
out.sort(key=lambda x:(-x["stock_score"],str(x.get("fans"))))
(K/"classified_bloggers.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("candidates",len(out))
print([(b["name"],b["stock_score"],b.get("desc","")[:35]) for b in out[:40]])
