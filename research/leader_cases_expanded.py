# -*- coding: utf-8 -*-
"""扩展主板非ST龙头案例库。"""
import json,re,pickle
from pathlib import Path
R=Path(r"E:/quant-dragon");names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
E=json.loads((R/"reports/leader_history.json").read_text(encoding="utf-8"));M=json.loads((R/"reports/leader_monthly.json").read_text(encoding="utf-8"))
def mainboard(c):
 c=str(c)[:6];return c.startswith(("600","601","603","605","000","001","002","003"))
def st(n):return str(n).startswith(("ST","*ST","S*ST","SST","退市"))
bad=("昨日","成交前十","换手前十","样本股","指数","全收益","B股","转债","次新","融资融券","沪股通","深股通","MSCI","标普","富时","央企","国企改革","地方国企","城市群","自贸区","一带一路","高价股","同花顺")
def base(t):
 t=re.sub(r"\((A股|B股)\)","",t)
 t=re.sub(r"(Ⅲ|Ⅱ|概念|板块|指数|全收益|A股)$","",t)
 return t.strip()
def cat(t):
 for k,c in [("AI","AI/算力"),("算力","AI/算力"),("芯片","半导体"),("半导体","半导体"),("光刻","半导体"),("MCU","半导体"),("证券","金融"),("多元金融","金融"),("银行","金融"),("保险","金融"),("军工","军工"),("机器人","机器人"),("汽车","汽车"),("光伏","新能源"),("锂","新能源"),("电池","新能源"),("储能","新能源"),("风电","新能源"),("医药","医药"),("医疗","医药"),("白酒","消费"),("食品","消费"),("养殖","农业"),("猪肉","农业"),("鸡","农业"),("种业","农业"),("煤炭","周期"),("有色","周期"),("铜","周期"),("黄金","周期"),("化工","周期"),("钢铁","周期"),("石油","周期"),("电力","公用"),("通信","科技"),("计算机","科技"),("软件","科技"),("传媒","传媒"),("游戏","传媒"),("房地产","地产"),("建筑","建筑"),("机械","制造"),("家电","消费")]:
  if k in t:return c
 return "其他"
rows=[]
for x in E:
 t=x["theme"]
 if any(k in t for k in bad):continue
 if not mainboard(x["leader_code"]) or st(x["leader"]):continue
 if not (0.18<=x["index_gain"]<=1.2 and 0.2<=x["leader_gain"]<=3):continue
 rows.append({"date":x["start"],"end":x["peak"],"theme":t,"base":base(t),"category":cat(t),"index_gain":x["index_gain"],"leader":x["leader"],"code":x["leader_code"],"leader_gain":x["leader_gain"],"first":x["leader_first"],"source":"episode"})
for x in M:
 t=x["theme"]
 if any(k in t for k in bad):continue
 if not mainboard(x["code"]) or st(x["leader"]):continue
 if not (0.2<=x["index_gain"]<=0.7 and 0.2<=x["leader_gain"]<=3):continue
 rows.append({"date":x["month"]+"01","end":x["month"]+"28","theme":t,"base":base(t),"category":cat(t),"index_gain":x["index_gain"],"leader":x["leader"],"code":x["code"],"leader_gain":x["leader_gain"],"first":x["first"],"source":"monthly"})
# dedupe base+year, keep highest
best={}
for x in rows:
 k=(x["base"],x["date"][:4])
 if k not in best or x["index_gain"]>best[k]["index_gain"]:best[k]=x
rows=sorted(best.values(),key=lambda x:(x["date"],-x["index_gain"]))
# select breadth: top per year per category + latest
sel=[];seen=set()
for x in rows:
 k=(x["date"][:4],x["category"])
 if k in seen:continue
 sel.append(x);seen.add(k)
# add overall top
for x in sorted(rows,key=lambda y:-y["index_gain"])[:40]:
 if x not in sel:sel.append(x)
sel.sort(key=lambda x:(x["date"],-x["index_gain"]))
# ensure Huawei example
if not any("华为昇腾" in x["theme"] for x in sel):
 for x in rows:
  if "华为昇腾" in x["theme"]:sel.append(x);break
(R/"reports").mkdir(exist_ok=True);(R/"docs").mkdir(exist_ok=True)
import csv
with (R/"docs/leader_cases_mainboard_20261211.csv").open("w",newline="",encoding="utf-8-sig") as f:
 w=csv.DictWriter(f,fieldnames=["date","end","category","theme","index_gain","leader","code","leader_gain","first"]);w.writeheader()
 for x in sel:w.writerow({k:(round(x[k],4) if isinstance(x[k],float) else x[k]) for k in w.fieldnames})
lines=["# 主板非ST龙头案例库（扩展版）","","> 只在沪深主板非ST中选龙头；完整CSV见同目录 leader_cases_mainboard_20261211.csv。","","| 时间 | 类别 | 板块/概念 | 指数涨幅 | 龙头 | 龙头涨幅 | 首次+10% |","|---|---|---|---:|---|---:|---|"]
for x in sel:
 lines.append(f"| {x['date']} | {x['category']} | {x['theme']} | {x['index_gain']*100:.0f}% | {x['leader']} {x['code']} | {x['leader_gain']*100:.0f}% | {x['first']} |")
(R/"docs/LEADER_CASES_20261211.md").write_text("\n".join(lines),encoding="utf-8")
print("all",len(rows),"selected",len(sel),"categories",sorted(set(x['category'] for x in sel)))
print("recent",[(x['date'],x['theme'],x['leader'],round(x['leader_gain']*100)) for x in sel[-20:]])
