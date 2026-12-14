# -*- coding: utf-8 -*-
"""九位UP语料覆盖与基础画像；只读 distillation/data/videos，不改生产。"""
import json,pickle,collections
from pathlib import Path
from datetime import datetime,timezone,timedelta
R=Path(__file__).resolve().parents[2];D=R/"distillation";OUT=D/"data/videos";C=timezone(timedelta(hours=8))
idx=pickle.load(open(R/"data/index/sse_daily.pkl","rb"));days=sorted(idx)
UPS={"3546929266952873":"擒龙先生","11430504":"来去由心","1593359860":"牛散赵哥","3706972811561025":"土豆看财报","471949556":"海螺复盘","3706966528494365":"_向阳阳阳阳","1124741569":"股林盟主_","625315686":"桃哥复盘-","95391373":"陈小群o","415328137":"财经导师大将之风","1730633213":"新晋作手"}
STAGES=["冰点","退潮","分歧","高潮","修复","反弹"];ACTIONS=["低吸","不追","兑现","休息","降仓","控仓","进攻","加仓","减仓","跑路"]
RULES=["5日线","中军","净额","缩量","放量","仓位","回撤","炸板","开板","背离","金叉","死叉","60分钟","日线","周线","缺口","支撑","压力","换手率","队长","护盘","降温","韭菜","国家队","财报","市盈率","ETF","美联储","过左峰","左峰","洗盘","试盘","汇金","连板","涨停","首板","龙虎榜","游资","机构"]
THEMES=["AI","半导体","机器人","光模块","CPO","算力","芯片","消费","商业航天","锂电","华为","昇腾","DeepSeek","可控核聚变","量子","网络安全","券商","金融","医药","军工","稀土","固态电池","汽车","传媒","游戏","地产","旅游","内需","银行","白酒","黄金","有色"]
def rets(d):
 if d not in idx:return None,None
 i=days.index(d);r1=r3=None
 if i+1<len(days):
  x=idx[days[i+1]];r1=(x.get("close")/x.get("open")-1)*100 if x.get("open") and x.get("close") else None
 if i+3<len(days) and idx[d].get("close"):r3=(idx[days[i+3]]["close"]/idx[d]["close"]-1)*100
 return r1,r3
def load(uid):
 rows=[]
 for p in (OUT/uid).glob("*.json"):
  d=json.loads(p.read_text(encoding="utf-8"));fr=d.get("frames") or [];ft=" ".join(x.get("text") or "" for x in fr);date=datetime.fromtimestamp(d["pubdate"],C).strftime("%Y%m%d") if d.get("pubdate") else "";r1,r3=rets(date);text=(d.get("title") or "")+" "+(d.get("transcript") or "")+" "+ft
  d.update(_date=date,_r1=r1,_r3=r3,_text=text,_frame_text=ft);rows.append(d)
 return rows
DATA={u:load(u) for u in UPS};cov={};analysis={}
for u,rows in DATA.items():
 cov[UPS[u]]={"uid":u,"videos":len(rows),"transcripts":sum(1 for x in rows if x.get("transcript")),"frames5":sum(1 for x in rows if len(x.get("frames") or [])>=5),"frames_any":sum(1 for x in rows if x.get("frames")),"transcript_chars":sum(len(x.get("transcript") or "") for x in rows),"frame_ocr_chars":sum(len(x.get("_frame_text") or "") for x in rows),"dates":[min(x["_date"] for x in rows if x["_date"]),max(x["_date"] for x in rows if x["_date"])] if rows else None}
(D/"analysis").mkdir(exist_ok=True);(D/"analysis/coverage_11up.json").write_text(json.dumps(cov,ensure_ascii=False,indent=1),encoding="utf-8")
# 2026 stats
base=[x for d in days if "20260101"<=d<="20261211" for x in [rets(d)[0]] if x is not None];base_stats={"n":len(base),"next":round(sum(base)/len(base),3),"win":round(sum(1 for x in base if x>0)/len(base)*100,1)}
by=collections.defaultdict(dict)
for u,rows in DATA.items():
 for x in rows:by[x["_date"]][u]=x
common11=sorted([d for d,x in by.items() if len(x)==11])
analysis["base26"]=base_stats;analysis["common11_dates"]=common11
for u,rows in DATA.items():
 r26=[x for x in rows if x["_date"]>="20260101"];rec={"videos":len(rows),"videos2026":len(r26),"themes":collections.Counter(t for v in r26 for t in THEMES if t in v["_text"]).most_common(15),"rules":collections.Counter(t for v in r26 for t in RULES if t in v["_text"]).most_common(20),"stages":{},"actions":{}}
 for lab in STAGES:
  sub=[v for v in r26 if lab in v["_text"] and v["_r1"] is not None]
  if sub:rec["stages"][lab]={"n":len(sub),"next":round(sum(v["_r1"] for v in sub)/len(sub),3),"win":round(sum(1 for v in sub if v["_r1"]>0)/len(sub)*100,1),"ret3":round(sum(v["_r3"] for v in sub if v["_r3"] is not None)/len([v for v in sub if v["_r3"] is not None]),3) if any(v["_r3"] is not None for v in sub) else None}
 for lab in ACTIONS:
  sub=[v for v in r26 if lab in v["_text"] and v["_r1"] is not None]
  if sub:rec["actions"][lab]={"n":len(sub),"next":round(sum(v["_r1"] for v in sub)/len(sub),3),"win":round(sum(1 for v in sub if v["_r1"]>0)/len(sub)*100,1)}
 analysis[UPS[u]]=rec
(D/"analysis/analysis_11up.json").write_text(json.dumps(analysis,ensure_ascii=False,indent=1),encoding="utf-8")
print(json.dumps(cov,ensure_ascii=False,indent=1));print(json.dumps(analysis,ensure_ascii=False,indent=1)[:3000])
