# -*- coding: utf-8 -*-
"""业务相关性过滤：THS成员 -> 同群相关 -> 业务相关 -> 同群弹性 -> 篮子。

业务相关 = 主营描述含概念关键词 OR 所属行业属于概念核心行业（成员占比>=10%）
          OR 概念内总市值前10%龙头（至少3只、最多10只）且公司简介提及该业务。

数据依赖（本地缓存，Tushare 2026-12-15 快照）：
  data/alt/stock_company_{SSE,SZSE,BSE}_20261215.json
  data/alt/stock_basic_20261215.json
  data/alt/basic_daily_20261214.pkl（当前总市值）
  data/live/v7/roles/book_history_20261214.json.gz（同群角色）
  data/plugin/quantbox_taxonomy.json（THS 388概念当前成员）
注意：成员/业务/市值均为当前快照，用于历史回测有前视；仅研究，不改P01。
"""
from __future__ import annotations
import gzip,json,re,collections,pickle
from pathlib import Path
import numpy as np
R=Path(__file__).resolve().parents[2]
ALIAS={
"CPO":["CPO","共封装光学","光模块","光通信","光器件","光引擎"],
"PCB":["PCB","印制电路板","印刷电路板","电路板","覆铜板"],
"PEEK材料":["PEEK","聚醚醚酮"],
"CRO概念":["CRO","医药研发外包","合同研究","临床研究"],
"AI PC":["AI PC","AIPC","个人电脑","PC"],
"AI手机":["AI手机","智能手机","手机"],
"AI眼镜":["AI眼镜","智能眼镜","AR眼镜","眼镜"],
"AI视频":["AI视频","视频","短剧","影视"],
"AI语料":["语料","数据标注","大模型","AI"],
"AIGC概念":["AIGC","生成式","AI","大模型","内容生成"],
"DeepSeek概念":["DeepSeek","深度求索","大模型","人工智能","AI","算力"],
"智谱AI":["智谱","大模型","人工智能","AI"],
"多模态AI":["多模态","大模型","人工智能","AI"],
"华为昇腾":["昇腾","华为","算力","服务器","AI","人工智能"],
"华为鲲鹏":["鲲鹏","华为","服务器","算力","信创"],
"华为欧拉":["欧拉","华为","操作系统","软件"],
"华为海思概念股":["海思","华为","芯片","半导体"],
"华为盘古":["盘古","华为","大模型","AI"],
"华为数字能源":["数字能源","华为","光伏","储能","充电"],
"华为手机":["华为","手机","消费电子"],
"鸿蒙概念":["鸿蒙","HarmonyOS","操作系统","华为"],
"英伟达概念":["英伟达","NVIDIA","GPU","算力","显卡"],
"数据中心(AIDC)":["数据中心","IDC","AIDC","算力","服务器"],
"东数西算(算力)":["东数西算","算力","数据中心","IDC"],
"液冷服务器":["液冷","服务器","散热","数据中心"],
"存储芯片":["存储","内存","闪存","芯片","HBM"],
"先进封装":["封装","先进封装","芯片","半导体"],
"第三代半导体":["碳化硅","氮化镓","第三代半导体","半导体","芯片"],
"固态电池":["固态电池","电池","电解质"],
"钠离子电池":["钠离子","钠电","电池"],
"减速器":["减速器","齿轮","传动","谐波"],
"传感器":["传感器","感知"],
"机器视觉":["机器视觉","视觉","图像"],
"工业母机":["机床","数控","工业母机"],
"人形机器人":["人形机器人","机器人","减速器","伺服"],
"机器人概念":["机器人","工业机器人","服务机器人","人形机器人","自动化","智能装备","智能制造","伺服","减速器","谐波","精密传动","机电一体化"],
"可控核聚变":["核聚变","聚变","超导"],
"脑机接口":["脑机接口","脑机","神经"],
"减肥药":["减肥","减重","GLP-1","司美格鲁肽","利拉鲁肽"],
"创新药":["创新药","新药","药物","药品","生物医药"],
"黄金概念":["黄金","金矿","贵金属"],
"稀土永磁":["稀土","永磁","磁材"],
"商业航天":["商业航天","卫星","火箭","航天"],
"卫星导航":["卫星导航","北斗","卫星"],
"低空经济":["低空","无人机","eVTOL","通航"],
"军工信息化":["军工","国防","信息化","通信"],
"海工装备":["海工","海洋工程","船舶","钻井"],
"白酒概念":["白酒","酒类","酒业","酿酒","黄酒","葡萄酒","啤酒","酒产品","酒类产品"],
"白酒":["白酒","酒类","酒业","酿酒","黄酒","葡萄酒","啤酒","酒产品","酒类产品"],
"乳业":["乳业","乳制品","牛奶","奶粉","酸奶","液态奶"],
"食品":["食品","饮料","休闲食品"],
"银行":["银行","存贷款","金融服务"],
"证券":["证券","经纪","投行","资产管理"],
"保险":["保险","寿险","财险"],
"房地产":["房地产","地产","物业开发","商品房"],
"钢铁":["钢铁","钢材","特钢","板材"],
"煤炭":["煤炭","采煤","焦煤","动力煤"],
"电力":["电力","发电","售电","火电","水电"],
"风电":["风电","风力发电","风机","叶片"],
"光伏":["光伏","太阳能","硅片","电池片","组件","逆变器"],
"核电":["核电","核能","核电站"],
}
STYLE=re.compile(r"ST|摘帽|退市|次新|新股|融资融券|转融券|沪股通|深股通|MSCI|富时|标普|预增|预减|预亏|预盈|扭亏|续盈|续亏|首亏|减亏|增亏|高送转|送转|填权|破净|低价|高价|百元|大盘|中盘|小盘|微盘|重仓|QFII|社保|证金|参股|创投|股权转让|举牌|回购|增持|减持|员工持股|股权激励|定增|配股|可转债|沪深300|中证|上证50|创业板|科创板|北交所|注册制|专精特新|国企改革|央企|中字头|中特估|高股息|红利|壳资源|并购重组|资产重组|借壳|分拆|昨日|涨停|跌停|连板|超跌|反弹|权重|题材|蓝筹|白马|高贝塔|低贝塔|同花顺|漂亮100|出海50|超级品牌|中韩自贸区|雄安新区|横琴新区|自贸区|长三角|京津冀|粤港澳|海峡两岸|一带一路|乡村振兴|共同富裕|赛马|新型城镇化|租售同权")
class Data:
 def __init__(self):
  self.tax=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"))["boards"]
  self.CM=collections.defaultdict(set);self.CN={}
  for v in self.tax.values():
   if v.get("type")!="concept":continue
   self.CN[v["name"]]=len(v.get("members") or [])
   for m in v.get("members") or []:self.CM[v["name"]].add(m["code"])
  self.comp={}
  for ex in ["SSE","SZSE","BSE"]:
   for r in json.loads((R/f"data/alt/stock_company_{ex}_20261215.json").read_text(encoding="utf-8")):self.comp[r["ts_code"]]=r
  self.basic={r["ts_code"]:r for r in json.loads((R/"data/alt/stock_basic_20261215.json").read_text(encoding="utf-8"))}
  mvraw=pickle.loads((R/"data/alt/basic_daily_20261214.pkl").read_bytes())["20261214"];self.MV={c:float(v.get("total_mv") or 0)/1e4 for c,v in mvraw.items()}
  W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"];W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
  self.any_days=collections.defaultdict(set);self.ela_days=collections.defaultdict(set)
  for x in W:
   d=x["confirmed"]
   for c,m in x["members"].items():
    self.any_days[c].add(d)
    if int(m)&4:self.ela_days[c].add(d)
 def name(self,c):return self.basic.get(c,{}).get("name","")
 def ok(self,c):
  n=self.name(c);return not any(k in n for k in ("ST","退"))
 def clean(self,name):
  s=re.sub(r"[（(].*?[)）]","",name)
  for suf in ("概念股","概念","板块","指数","样本股","成份股","成分股","主题","产业","行业"):
   if s.endswith(suf) and len(s)>len(suf):s=s[:-len(suf)]
  return s.strip()
 def keywords(self,name):
  if name in ALIAS:return ALIAS[name]
  s=self.clean(name);out=[s]
  for t in re.split(r"[、/和及与\-—+＋]",s):
   t=t.strip()
   if len(t)>=2:out.append(t)
  for x in list(out):
   for g in ("概念","板块","产业","行业","主题","链","股份","集团","中国"):
    if x.endswith(g) and len(x)>len(g)+1:out.append(x[:-len(g)])
  return list(dict.fromkeys([x for x in out if len(x)>=2]))
 def is_style(self,name):return bool(STYLE.search(name))
 def core_industries(self,name):
  ct=collections.Counter(self.basic.get(c,{}).get("industry","?") for c in self.CM[name]);n=len(self.CM[name])
  core={ind for ind,k in ct.items() if k>=max(2,0.10*n)}
  return ct,core
 def leaders(self,name):
  n=len(self.CM[name]);topn=max(3,min(10,int(np.ceil(0.10*n))))
  return set(sorted(self.CM[name],key=lambda c:-self.MV.get(c,0.0))[:topn])
 def classify(self,name):
  kws=self.keywords(name);ct,core=self.core_industries(name);leaders=self.leaders(name)
  rel={c for c in self.CM[name] if self.any_days.get(c)}
  biz={};detail={}
  for c in rel:
   rr=self.comp.get(c) or {};mb=rr.get("main_business") or "";intro=rr.get("introduction") or "";ind=self.basic.get(c,{}).get("industry","")
   kw=[k for k in kws if k.lower() in mb.lower()];kw_intro=[k for k in kws if k.lower() in intro.lower()];indm=ind in core;ld=c in leaders
   # 主营直接相关 / 核心行业 / 非主营但概念内龙头且简介提及业务
   if kw or indm or (ld and kw_intro):
    biz[c]=(bool(kw),bool(kw_intro),indm,ld);detail[c]=dict(main_business=mb[:100],industry=ind,kw=kw,kw_intro=kw_intro,indm=indm,leader=ld)
  elastic={c for c in biz if self.ela_days.get(c) and self.ok(c)}
  return dict(name=name,ths_n=len(self.CM[name]),related=rel,biz=biz,elastic=elastic,kws=kws,core=core,leaders=leaders,detail=detail)
if __name__=="__main__":
 d=Data()
 print("concepts",len(d.CM))
 for nm in ["白酒概念","机器人概念","华为昇腾","DeepSeek概念","CPO","黄金概念","创新药","固态电池","稀土永磁","ST板块","雄安新区"]:
  if nm not in d.CM:continue
  r=d.classify(nm);print("\n==",nm,"THS",r["ths_n"],"related",len(r["related"]),"biz",len(r["biz"]),"elastic_biz",len(r["elastic"]),"style",d.is_style(nm),"core",r["core"])
  if nm in ("白酒概念","华为昇腾","DeepSeek概念"):
   print("biz:",[(d.name(c),r["detail"][c]) for c in list(r["biz"])[:8]])
   if nm=="白酒概念":print("巨力",("002342.SZ" in r["biz"],"002342.SZ" in r["leaders"]),"related",("002342.SZ" in r["related"]))
