# -*- coding: utf-8 -*-
"""全量388个同花顺概念：
1) 依据同群情况剔除概念里没同群关联的股票；
2) 同群弹性角色为主，高波动前20篮子；
3) 250交易日窗口高低与区间位置；
4) 代表弹性票（市值<=800亿；表内出现次数最多/最少；同次数取波动率更大）。
只读研究，不改P01。
"""
import gzip,json,collections,pickle
from pathlib import Path
import numpy as np,pandas as pd
R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/all_concepts_250";OUT.mkdir(parents=True,exist_ok=True)
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
CM=collections.defaultdict(set);CN={}
for k,v in BOARDS.items():
 if v.get("type")!="concept":continue
 CN[v["name"]]=len(v.get("members") or [])
 for m in v.get("members") or []:CM[v["name"]].add(m["code"])
MASTER=pickle.loads((R/"data/alt/v7_security_master.pkl").read_bytes());NAMES=MASTER.get("names") or {}
def nm(c):
 for a,b,n in NAMES.get(c,()):
  if a<="20261215" and (not b or "20261215"<=b):return n
 return c
def ok_name(c):
 n=nm(c);return not any(k in n for k in ("ST","退"))
# same-group related / elastic
any_days=collections.defaultdict(set);ela_days=collections.defaultdict(set);wave_days=collections.Counter()
for x in W:
 d=x["confirmed"];wave_days[d]+=1
 for c,m in x["members"].items():
  any_days[c].add(d)
  if int(m)&4:ela_days[c].add(d)
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)};CPOS={c:i for i,c in enumerate(CODES)};PCT=Z["pct_chg"]
DATES=[d for d in DAYS if "20230101"<=d<="20261214"];BASE="20221230";ALLD=[d for d in DAYS if BASE<=d<="20261214"];IDX=[POS[d] for d in DATES]
mvraw=pickle.loads((R/"data/alt/basic_daily_20261214.pkl").read_bytes())["20261214"];MV={c:float(v.get("total_mv") or 0)/1e4 for c,v in mvraw.items()}
def vol(c):
 j=CPOS.get(c)
 if j is None:return 0.0
 return float(np.nanstd(PCT[IDX,j])*np.sqrt(242))
def idx_basket(codes):
 cols=[CPOS[c] for c in codes];out=[]
 for d in ALLD:
  t=POS[d];row=PCT[t,cols];ok=np.isfinite(row);out.append(float(np.nanmean(row[ok]))/100 if ok.any() else 0.0)
 s=pd.Series(out,index=pd.to_datetime(ALLD));return 100.0*(1+s).cumprod()
# first pass baskets for all concepts
items=[]
for name in sorted(CM):
 members=CM[name];related={c for c in members if any_days.get(c)};elas={c for c in members if ela_days.get(c) and ok_name(c)}
 ranked=sorted(elas,key=lambda c:-vol(c))[:20] if elas else []
 items.append(dict(name=name,ths_n=len(members),related_n=len(related),elastic_n=len(elas),basket=ranked,members=members,related=related,elas=elas))
# occurrence across all 388 baskets
occ=collections.Counter()
for it in items:
 for c in it["basket"]:occ[c]+=1
rows=[];daily={}
for it in items:
 name=it["name"];basket=it["basket"];elas=it["elas"]
 rec=dict(name=name,ths_n=it["ths_n"],related_n=it["related_n"],elastic_n=it["elastic_n"],basket_n=len(basket),basket_vol=0.0,current=None,high=None,low=None,high_date=None,low_date=None,position_pct=None,distance_high_pct=None,ret=None,maxdd=None,mdd_dt=None,ticket=None,least_ticket=None,eligible_n=0,status="ok")
 if not it["related_n"]:rec["status"]="no_related"
 elif not elas:rec["status"]="no_elastic"
 if basket and elas:
  idx=idx_basket(basket);idx=idx[idx.index>=pd.Timestamp("2023-01-03")];win=idx.iloc[-251:];daily[name]=idx
  hi=float(win.max());hidx=win.idxmax();lo=float(win.min());lidx=win.idxmin();cur=float(idx.iloc[-1]);pos=(cur-lo)/(hi-lo)*100 if hi>lo else 50.0
  # use all elastic stock days for range? no; index from basket only
  rec.update(basket_vol=round(float(np.mean([vol(c) for c in basket])),1),current=round(cur,1),high=round(hi,1),low=round(lo,1),high_date=str(hidx.date()),low_date=str(lidx.date()),position_pct=round(pos,2),distance_high_pct=round((cur/hi-1)*100,2),ret=round(float((idx.iloc[-1]/idx.iloc[0]-1)*100),1),maxdd=round(float((idx/idx.cummax()-1).min()*100),1),mdd_dt=str((idx/idx.cummax()-1).idxmin().date()))
  cand=[]
  for c in basket:
   m=MV.get(c,0.0)
   if 0<m<=800 and ok_name(c):cand.append(dict(code=c,name=nm(c),occurrences=int(occ[c]),vol=round(vol(c),1),mv_yi=round(m,1)))
  rec["eligible_n"]=len(cand)
  if cand:
   rec["ticket"]=sorted(cand,key=lambda z:(-z["occurrences"],-z["vol"],z["code"]))[0]
   rec["least_ticket"]=sorted(cand,key=lambda z:(z["occurrences"],-z["vol"],z["code"]))[0]
 rows.append(rec)
rows.sort(key=lambda x:(-(x["position_pct"] if x["position_pct"] is not None else -999),x["name"]))
(OUT/"all_concepts_position_tickets.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
# daily index series for 250d charts
df=pd.DataFrame(daily);df.index=pd.to_datetime(df.index);df.to_csv(OUT/"all_concepts_index_daily.csv",encoding="utf-8-sig")
from collections import Counter
print("total",len(rows),"status",Counter(x["status"] for x in rows),"no_ticket",sum(1 for x in rows if x["ticket"] is None),"valid_pos",sum(1 for x in rows if x["position_pct"] is not None))
for nmx in ["机器人概念","DeepSeek概念","华为昇腾","PEEK材料","黄金","CPO","AI手机"]:
 x=next((r for r in rows if r["name"]==nmx),None);print(nmx,None if x is None else (x["ths_n"],x["related_n"],x["elastic_n"],x["basket_n"],x["position_pct"],x["ticket"]["name"] if x["ticket"] else None,x["least_ticket"]["name"] if x["least_ticket"] else None))
