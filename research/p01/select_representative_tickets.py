# -*- coding: utf-8 -*-
"""按用户口径为每个细概念选出唯一代表弹性票：
只保留总市值<=800亿；在全部细概念弹性票表中的出现次数最多；次数相同则取年化波动率更大者。
只读研究，不改P01。
"""
import json,pickle,collections
from pathlib import Path
import numpy as np
R=Path(__file__).resolve().parents[2];A=R/"distillation/analysis/elastic_theme_cycles"
d=json.loads((A/"range_position_250.json").read_text(encoding="utf-8"))
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)};CPOS={c:i for i,c in enumerate(CODES)};PCT=Z["pct_chg"]
IDX=[POS[d] for d in DAYS if "20230101"<=d<="20261214"]
def vol(code):
 j=CPOS.get(code)
 if j is None:return 0.0
 return float(np.nanstd(PCT[IDX,j])*np.sqrt(242))
mv=pickle.loads((R/"data/alt/basic_daily_20261214.pkl").read_bytes())["20261214"]
mv_yi={c:float(v.get("total_mv") or 0)/1e4 for c,v in mv.items()}
# occurrences across the current elastic ticket table (all concepts)
occ=collections.Counter()
for x in d:
 for t in x.get("elastic_tickets",[]):occ[t["code"]]+=1
rows=[];no_cap=0
for x in d:
 cand=[]
 for t in x.get("elastic_tickets",[]):
  c=t["code"];m=mv_yi.get(c,0.0)
  if 0<m<=800:
   cand.append(dict(code=c,name=t["name"],occurrences=int(occ[c]),vol=round(vol(c),1),mv_yi=round(m,1)))
 if not cand:
  no_cap+=1;pick=None;least=None
 else:
  pick=sorted(cand,key=lambda z:(-z["occurrences"],-z["vol"],z["code"]))[0]
  least=sorted(cand,key=lambda z:(z["occurrences"],-z["vol"],z["code"]))[0]
 rows.append(dict(name=x["name"],position_pct=x["position_pct"],current=x["current"],high=x["high"],low=x["low"],high_date=x["high_date"],low_date=x["low_date"],ticket=pick,least_ticket=least,eligible_n=len(cand)))
rows.sort(key=lambda z:(-z["position_pct"],z["name"]))
(A/"ticket_selection_250.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
print("n",len(rows),"no_cap",no_cap)
for nm in ["PEEK材料","减速器","人形机器人","信创","黄金","铜"]:
 x=next((r for r in rows if r["name"]==nm),None); print(nm,"MOST",x["ticket"] if x else None,"LEAST",x["least_ticket"] if x else None)
print("top",[(r["name"],r["ticket"]["name"],r["ticket"]["occurrences"],r["ticket"]["vol"],r["ticket"]["mv_yi"]) for r in rows[:8]])
