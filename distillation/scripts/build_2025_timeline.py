# -*- coding: utf-8 -*-
"""2025年同群行情时间线：按自然月/阶段统计角色同群的主导行业、概念、锚点与龙头。只读研究。"""
from __future__ import annotations
import gzip,json,collections,pickle
from pathlib import Path
R=Path(__file__).resolve().parents[2];D=R/"distillation";A=D/"analysis"
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20250101"<=x["confirmed"]<="20251231"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
MASTER=pickle.loads((R/"data/alt/v7_security_master.pkl").read_bytes());NAMES=MASTER.get("names") or {}
def nm(c):
 for a,b,n in NAMES.get(c,()):
  if a<="20261214" and (not b or "20261214"<=b):return n
 return c
sec={};con={};cn={}
for k,v in BOARDS.items():
 t=v.get("type")
 for m in v.get("members") or []:
  c=m["code"]
  if t=="sector":sec.setdefault(c,set()).add(v["name"])
  elif t=="concept":con.setdefault(c,set()).add(v["name"])
 if t=="concept":cn[v["name"]]=len(v.get("members") or [])
BAD=("股通","融资融券","转融券","MSCI","富时","标普","预增","预亏","预盈","业绩","年报","中报","季报","送转","次新","ST","摘帽","破净","低价","大盘","中盘","小盘","重仓","QFII","社保","参股","创投","股权转让","举牌","回购","增持","员工持股","股权激励","定增","可转债","沪深300","中证","上证50","创业板","科创板","北交所","注册制","专精特新","国企改革","央企","一带一路","西部大开发","自贸区","证金持股","同花顺漂亮100")
def ok(n):return not any(b in n for b in BAD)
ALIAS={"CPO":"CPO/光模块","共封装光学(CPO)":"CPO/光模块","光通信":"CPO/光模块","光纤概念":"CPO/光模块","AIGC概念":"AIGC","AI应用":"AI应用","文化传媒概念":"文化传媒","短剧游戏":"短剧/游戏","虚拟现实":"VR/虚拟现实","抖音概念(字节概念)":"抖音/字节","IP经济(谷子经济)":"IP经济","AI眼镜":"AI眼镜","手机游戏":"游戏","小金属概念":"小金属","金属铜":"铜","黄金概念":"黄金","智能电网":"智能电网","特高压":"特高压","可控核聚变":"可控核聚变","核能核电":"核电","煤化工概念":"煤化工","煤炭概念":"煤炭","高股息精选":"高股息","创新药":"创新药","医药电商":"医药电商","仿制药一致性评价":"仿制药","流感":"流感","肝炎概念":"肝炎","PCB概念":"PCB","液冷服务器":"液冷/算力","先进封装":"先进封装","存储芯片":"存储芯片","第三代半导体":"第三代半导体","特斯拉概念":"特斯拉","减速器":"减速器","华为汽车":"华为汽车","智能座舱":"智能座舱","毫米波雷达":"毫米波雷达","6G概念":"6G","物业管理":"物业管理","鸿蒙概念":"鸿蒙","区块链":"区块链","网络安全":"网络安全","智慧政务":"智慧政务","数据安全":"数据安全","量子科技":"量子科技","卫星导航":"卫星导航","商业航天":"商业航天","军工":"军工","海工装备":"海工装备","超超临界发电":"超超临界发电","抽水蓄能":"抽水蓄能","碳中和":"碳中和"}
def cname(n):return ALIAS.get(n,n)
def agg(ws):
 sc=collections.Counter();cc=collections.Counter();anch=collections.Counter();lead=collections.Counter()
 for x in ws:
  anch[x["anchor"]]+=1;codes=set()
  for c,m in x["members"].items():
   mm=int(m)
   if mm&1:lead[c]+=1
   if mm&3:codes.add(c)
  for c in codes:
   for s in sec.get(c,()):sc[s]+=1
   for n in con.get(c,()):
    if ok(n) and cn.get(n,1)<=300:cc[cname(n)]+=1
 return sc,cc,anch,lead
out={"source":"book_history_20261214 / THS taxonomy 2026-12-02 / 同群龙头+中军","months":{},"phases":{}}
for month in [f"2025{m:02d}" for m in range(1,13)]:
 ws=[x for x in W if x["confirmed"][:6]==month]
 if not ws:continue
 sc,cc,anch,lead=agg(ws)
 out["months"][month]=dict(waves=len(ws),dates=len({x["confirmed"] for x in ws}),sectors=sc.most_common(8),concepts=cc.most_common(10),anchors=[[nm(c),v] for c,v in anch.most_common(5)],leaders=[[nm(c),v] for c,v in lead.most_common(5)])
PH=[("P1","20250102","20250331","机器人/汽车零部件+AI算力"),("P2","20250401","20250430","零售/百货+汽车"),("P3","20250501","20250531","军工/海工+汽车"),("P4","20250601","20250630","创新药/金融科技/军工"),("P5","20250701","20250930","PCB/CPO/液冷+创新药/有色"),("P6","20251001","20251031","有色/小金属/黄金"),("P7","20251101","20251130","电网/电池/钠电/零售旅游"),("P8","20251201","20251231","汽车/零售+卫星/商业航天")]
for pid,lo,hi,label in PH:
 ws=[x for x in W if lo<=x["confirmed"]<=hi];sc,cc,anch,lead=agg(ws)
 out["phases"][pid]=dict(label=label,start=lo,end=hi,waves=len(ws),dates=len({x["confirmed"] for x in ws}),sectors=sc.most_common(8),concepts=cc.most_common(10),leaders=[[nm(c),v] for c,v in lead.most_common(8)],anchors=[[nm(c),v] for c,v in anch.most_common(5)])
A.mkdir(parents=True,exist_ok=True);(A/"2025_timeline.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])
