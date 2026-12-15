# -*- coding: utf-8 -*-
"""B方案（346业务概念门+业务过滤+同群角色）全维度条件/参数叉乘寻参，再与基线对比。
结论：3888组全因子中B最好仍低于基线；事件级回放为快速近似，基线精确复现。
事件级快速回测：候选表来自一次 choose（放宽PCT区间），参数叉乘只改候选过滤/排序/开盘/卖出参数。
搜索空间：
  role_preset: base / fast / slow（角色库窗口、相关性、规模、强弱阈值）
  rank: insec / gain / sector / conc
  strong_priority: on / off
  PCT_B: 4.5 / 5.5 / 6.5
  PCT_MAX: 9.5 / 10.5
  ABORT_OPEN_GAP: 2 / 3 / 4
  TRAIL: 4% / 5% / 6%
  HOLD_SESSIONS: 3 / 4 / 5
= 3*4*2*3*2*3*3*3 = 3888 组（B固定概念门+业务过滤）。
注意：成员/业务/指数仍为当前快照；非PIT；结果严禁直接上线。
"""
from __future__ import annotations
import json,pickle,time,itertools,collections
from collections import defaultdict
from pathlib import Path
from math import sqrt
import numpy as np,pandas as pd
from research.p01.verify_online import panel, match, START, END
from research.p01.business_filter import Data
import engine.v7_peer as vp
from engine.v7_peer import Book
from online.p01.roles_market import Market
from online.p01.roles_pick import choose
from online.p01.roles_exit import judge_one
from config import roles_online as rule
from config.fees import round_trip_pct
from engine.v7_rank import rank_key
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/"artifacts/p01_business_388_grid";OUT.mkdir(parents=True,exist_ok=True)
data=Data();rows=json.loads((ROOT/"distillation/analysis/business_elastic_250/business_position_tickets.json").read_text(encoding="utf-8"));valid=[x["name"] for x in rows if x["status"]=="ok"]
full=pickle.loads((ROOT/"data/ths/ths_daily_full.pkl").read_bytes());name_to_code={}
for code,v in full.items():name_to_code.setdefault(v.get("name"),code)
tax_by_name={v["name"]:v for v in data.tax.values() if v.get("type")=="concept"}
series={};construct=[]
for nm in valid:
 b=tax_by_name.get(nm,{});code=b.get("code");base=b.get("aliasOf") or nm;found=None;cand=[code]
 bb=tax_by_name.get(base)
 if bb:cand.append(bb.get("code"))
 cand += [name_to_code.get(base),name_to_code.get(nm)]
 for c in cand:
  if c and c in full:found=(c,full[c]);break
 if found:series[nm]=found
 else:construct.append(nm)
Z=np.load(ROOT/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False);ZD=[str(x) for x in Z["days"]];ZC=[str(x) for x in Z["codes"]];ZCP={c:i for i,c in enumerate(ZC)};ZPCT=Z["pct_chg"]
for nm in construct:
 cols=[ZCP[c] for c in data.CM.get(nm,()) if c in ZCP]
 if cols:
  ret=np.nanmean(ZPCT[:,cols],axis=1);series[nm]=(f"constructed:{nm}",dict(dates=ZD,close=(np.cumprod(1+np.nan_to_num(ret))*100).tolist(),name=nm))
bull_by_day=collections.defaultdict(set)
for nm,(code,rec) in series.items():
 closes=dict(zip(rec["dates"],rec["close"]));days=rec["dates"]
 for i in range(56,len(days)):
  q=np.array([closes.get(d,np.nan) for d in days[i-56:i]],float)
  if np.isfinite(q).all() and q[-7:].mean()>q[-28:].mean()>q.mean():bull_by_day[days[i]].add(nm)
code_concepts=collections.defaultdict(list)
for nm in series:
 for c in data.CM.get(nm,()):code_concepts[c].append(nm)
BIZ={}
def biz(nm):
 if nm not in BIZ:
  try:BIZ[nm]=set(data.classify(nm)["biz"])
  except Exception:BIZ[nm]=set()
 return BIZ[nm]
def allowedB(code,day):
 cb=code_concepts.get(code,[]);bull=[nm for nm in cb if nm in bull_by_day.get(day,set())]
 return any(code in biz(nm) for nm in bull),len(bull)
# role presets: patch engine.v7_peer constants before Book(p)
BASE_ATTRS={k:getattr(vp,k) for k in ["BURSTS","FIRST","MAX_AGE","MAX_SIZE","MIN_CORR","MOVE","SHARE","STRONG_N","WEAK_N","WINDOW"]}
PRESETS={
 "base":{},
 "fast":{"WINDOW":40,"MIN_CORR":0.25,"MAX_SIZE":20,"STRONG_N":3,"WEAK_N":1},
 "slow":{"WINDOW":80,"MIN_CORR":0.35,"MAX_SIZE":40,"STRONG_N":5,"WEAK_N":3},
}
p=panel();m=Market(p,replay=True)
tables={};books={}
for rp,patch in PRESETS.items():
 t0=time.time()
 for k,v in BASE_ATTRS.items():setattr(vp,k,v)
 for k,v in patch.items():setattr(vp,k,v)
 book=Book(p);books[rp]=book
 oldb,oldm=rule.PCT_B,rule.PCT_MAX;rule.PCT_B,rule.PCT_MAX=4.0,11.0
 byday=defaultdict(list)
 for t in range(p.pos[START],len(p.days)):
  day=p.days[t];rec,_,base=choose(m,book,day,details=False)
  for r in rec.get("all_candidates") or []:
   ab,nb=allowedB(r["code"],day);lab=r.get("peer_lock") or {}
   row=dict(signal=day,code=r["code"],name=r["name"],pct=float(r["pct"]),insec=r["insec"],sector_5d=float(r["sector_5d"]) if r.get("sector_5d") is not None else 0.0,gain_since_low=float(r.get("gain_since_low") or 0.0),peer_strong=bool(r["peer"]["strong"]),peer_weak=bool(r["peer"]["weak"]),allowedB=ab,n_bull_current=nb,peer=r["peer"],peer_lock=r["peer_lock"],signal_close=r.get("signal_close"))
   row["rank_insec"]=r["insec"]
   row["rank_gain"]=rank_key("gain",gain_since_low=row["gain_since_low"])
   row["rank_sector"]=rank_key("sector",sector_strength=row["sector_5d"]/100.0)
   row["rank_conc"]=rank_key("conc",bull_concepts=nb,gain_since_low=row["gain_since_low"])
   byday[day].append(row)
 rule.PCT_B,rule.PCT_MAX=oldb,oldm;tables[rp]=byday
 print("table",rp,len(byday),sum(len(v) for v in byday.values()),"time",round(time.time()-t0,1),flush=True)
# event simulator
SIDE=sqrt(1-round(round_trip_pct(1_000_000),8)/100)
def event(rp,bmode,rank,strong,pct_b,pct_max,gap,trail,hold):
 rule.ABORT_OPEN_GAP_PCT=float(gap);rule.TRAIL=float(trail);rule.HOLD_SESSIONS=int(hold)
 book=books[rp];rows_by=tables[rp];bids=[];nav=[];held=pending=bid=None;cash,units=1.0,0.0
 for t in range(p.pos[START],len(p.days)):
  day=p.days[t]
  sold=bought=missed=0
  if pending:
   price=match(p,t,held["code"],"sell")
   if price is None:pass
   else:cash=units*price*SIDE;bids[-1].update(exit=day,net=cash/bids[-1]["spent"]-1);held=pending=None;sold=1
  if bid:
   price=match(p,t,bid["code"],"buy")
   if price:
    held=dict(code=bid["code"],entry_date=day,peer_lock=bid["peer_lock"]);units=cash*SIDE/price;cash=0.0;bought=1;bids[-1].update(entry=day)
   else:missed=1
   bid=None
  positions=[];navv=cash
  if held:
   navv=units*p.mark[t,p.col[held["code"]]]
   if pending:positions.append(pending)
   else:
    x=judge_one(book,m.scores,day,held,bids[-1]["signal"],held["peer_lock"]);positions.append(x)
    if x["action"]=="sell":pending=x;bids[-1].update(exit_signal=day)
  if not held and not pending and not bid and day<END:
   cands=[r for r in rows_by.get(day,[]) if ((not bmode) or r["allowedB"]) and pct_b<r["pct"]<=pct_max]
   if cands:
    key=lambda r: ((r["peer_strong"] if strong else False),*r["rank_"+rank])
    cands.sort(key=key,reverse=True);bid=cands[0];bids.append(dict(signal=day,code=bid["code"],spent=cash))
  nav.append(dict(day=day,nav=navv,cash=cash,positions=int(bool(held)),bids=int(bool(bid)),pending=int(bool(pending)),buys=bought,sells=sold,missed=missed))
 closed=[v for v in bids if "exit" in v];navd=pd.DataFrame(nav);wins=sum(r["net"]>1e-12 for r in closed)
 return dict(orders=len(closed),wins=wins,win_pct=100*wins/len(closed) if closed else 0,net=float((navd.nav.iloc[-1]-1)*100),dd=float((1-navd.nav/navd.nav.cummax()).max()*100)),bids,navd
# validate baseline and B baseline
for bmode,label in [(False,"base"),(True,"B")]:
 res,bids,navd=event("base",bmode,"insec",True,5.5,9.5,3.0,0.05,4)
 print("VALID",label,res,"orders",len(bids),flush=True)
# grid
RANKS=["insec","gain","sector","conc"];STRONGS=[True,False];PB=[4.5,5.5,6.5];PM=[9.5,10.5];GAPS=[2.0,3.0,4.0];TRAILS=[0.04,0.05,0.06];HOLDS=[3,4,5]
grid=[];t0=time.time()
for rp in ["base","fast","slow"]:
 for rank,strong,pb,pm,gap,trail,hold in itertools.product(RANKS,STRONGS,PB,PM,GAPS,TRAILS,HOLDS):
  res,bids,navd=event(rp,True,rank,strong,pb,pm,gap,trail,hold)
  train=navd[navd.day<="20241231"];test=navd[navd.day>="20250101"]
  tr=float((train.nav.iloc[-1]-1)*100) if len(train) else 0;te=float((test.nav.iloc[-1]/test.nav.iloc[0]-1)*100) if len(test) else 0
  grid.append(dict(role=rp,rank=rank,strong=strong,pct_b=pb,pct_max=pm,gap=gap,trail=trail,hold=hold,orders=res["orders"],wins=res["wins"],win_pct=res["win_pct"],net=res["net"],dd=res["dd"],train=tr,test=te))
g=pd.DataFrame(grid);g.to_csv(OUT/"grid_results.csv",index=False,encoding="utf-8-sig")
print("grid",len(g),"time",round(time.time()-t0,1),flush=True)
print("top full",g.sort_values("net",ascending=False).head(10).to_string(index=False),flush=True)
print("top train",g.sort_values("train",ascending=False).head(10).to_string(index=False),flush=True)
# baseline periods
bres,bb,bnav=event("base",False,"insec",True,5.5,9.5,3.0,0.05,4)
bt=bnav[bnav.day<="20241231"];bte=bnav[bnav.day>="20250101"]
out=dict(baseline=dict(orders=bres["orders"],net=bres["net"],dd=bres["dd"],train=float((bt.nav.iloc[-1]-1)*100),test=float((bte.nav.iloc[-1]/bte.nav.iloc[0]-1)*100)),best_full=g.sort_values("net",ascending=False).head(20).to_dict("records"),best_train=g.sort_values("train",ascending=False).head(20).to_dict("records"),n=len(g))
(OUT/"summary.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print("BASE",out["baseline"],flush=True)
