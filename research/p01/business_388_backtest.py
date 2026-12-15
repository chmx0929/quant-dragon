# -*- coding: utf-8 -*-
"""研究性代理回测：把概念门从P01当前观察概念扩展到388个THS概念中的346个业务概念。
7个缺失历史指数的概念：5个aliasOf映射真实指数（光通信/免疫治疗/CPO/CXO/复合铜板），
风沙治理/MLCC概念用当前成员等权回补；结果A/B均低于基线。
- 基线：P01 角色单仓 12/4/19（verify_online 同款）
- A：候选必须属于至少一个当前346业务概念，且该概念在信号日处于多头（THS概念指数 MA7>MA28>MA56）
- B：A + 候选必须与至少一个信号日多头业务概念“业务相关”（business_filter）
- 注意：概念成员和业务相关用2026-12当前快照，历史回测存在前视；仅作方向测试，不能作上线依据。
"""
from __future__ import annotations
import json,pickle,time,collections
from collections import defaultdict
from pathlib import Path
from math import sqrt
import numpy as np,pandas as pd
from research.p01.verify_online import panel, match, START, END
from research.p01.business_filter import Data
from engine.v7_peer import Book
from online.p01.roles_market import Market
from online.p01.roles_pick import choose
from online.p01.roles_exit import judge_one, plan
from config import roles_online as rule
from config.fees import round_trip_pct
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/"artifacts/p01_business_388_backtest";OUT.mkdir(parents=True,exist_ok=True)
data=Data()
rows=json.loads((ROOT/"distillation/analysis/business_elastic_250/business_position_tickets.json").read_text(encoding="utf-8"))
valid=[x["name"] for x in rows if x["status"]=="ok"]
# concept index: actual THS index via taxonomy aliasOf; fallback construct from current members
full=pickle.loads((ROOT/"data/ths/ths_daily_full.pkl").read_bytes());name_to_code={}
for code,v in full.items():name_to_code.setdefault(v.get("name"),code)
tax_by_name={v["name"]:v for v in data.tax.values() if v.get("type")=="concept"}
series={};construct=[]
for nm in valid:
 b=tax_by_name.get(nm,{});code=b.get("code");base=b.get("aliasOf") or nm;found=None
 cand=[code]
 bb=tax_by_name.get(base)
 if bb:cand.append(bb.get("code"))
 cand += [name_to_code.get(base),name_to_code.get(nm)]
 for c in cand:
  if c and c in full:found=(c,full[c]);break
 if found:series[nm]=found
 else:construct.append(nm)
print("valid",len(valid),"with historical THS index",len(series),"to construct",len(construct),construct,flush=True)
# current 346 concept membership (invert)
valid_set=set(series);code_concepts=defaultdict(list)
for nm in valid_set:
 for c in data.CM.get(nm,()):code_concepts[c].append(nm)
print("codes in current valid concepts",len(code_concepts),flush=True)
# align concept close and bull; construct missing concepts from current members
p=panel();daypos={d:i for i,d in enumerate(p.days)}
Z=np.load(ROOT/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
ZDAYS=[str(x) for x in Z["days"]];ZCODES=[str(x) for x in Z["codes"]];ZPOS={d:i for i,d in enumerate(ZDAYS)};ZCPOS={c:i for i,c in enumerate(ZCODES)};ZPCT=Z["pct_chg"]
for nm in construct:
 cols=[ZCPOS[c] for c in data.CM.get(nm,()) if c in ZCPOS]
 if not cols:continue
 ret=np.nanmean(ZPCT[:,cols],axis=1)
 close=np.cumprod(1+np.nan_to_num(ret))*100.0
 dates=ZDAYS
 series[nm]=(f"constructed:{nm}",dict(dates=dates,close=close.tolist(),name=nm))
print("with constructed total",len(series),flush=True)
bull_by_day=defaultdict(set);concept_dates={}
for nm,(code,rec) in series.items():
 closes=dict(zip(rec["dates"],rec["close"]));arr=np.array([closes.get(d,np.nan) for d in p.days],dtype=float);concept_dates[nm]=arr
 for i,day in enumerate(p.days):
  q=arr[i-56:i]
  if len(q)==56 and np.isfinite(q).all() and q[-7:].mean()>q[-28:].mean()>q.mean():bull_by_day[day].add(nm)
print("bull day range",min(bull_by_day) if bull_by_day else None,max(bull_by_day) if bull_by_day else None,"days",len(bull_by_day),flush=True)
BIZ={}
def biz(nm):
 if nm not in BIZ:
  try:BIZ[nm]=set(data.classify(nm)["biz"])
  except Exception:BIZ[nm]=set()
 return BIZ[nm]
def allowed(cand,day,mode):
 concepts=code_concepts.get(cand["code"]) or []
 bull=bull_by_day.get(day,set())
 for nm in concepts:
  if nm not in bull:continue
  if mode=="concept":return True
  if mode=="concept_business":
   if cand["code"] in biz(nm):return True
 return False
def simulate(m,book,mode="baseline"):
 p=m.p;side=sqrt(1-round(round_trip_pct(1_000_000),8)/100);bids=[];nav=[];held=pending=bid=None;cash,units=1.0,0.0;stat=defaultdict(int)
 for t in range(p.pos[START],len(p.days)):
  day=p.days[t];rec,_,base=choose(m,book,day,details=False)
  if mode!="baseline":
   allc=list(rec.get("all_candidates") or [])
   kept=[c for c in allc if allowed(c,day,mode)]
   stat["cand_total"]+=len(allc);stat["cand_kept"]+=len(kept);stat["cand_dropped"]+=len(allc)-len(kept)
   if allc and kept and allc[0]["code"]!=kept[0]["code"]:stat["top_changed"]+=1
   rec["candidates"]=kept[:10];rec["all_candidates"]=kept;rec["n_candidates"]=len(kept)
  sold=bought=missed=delayed=0
  if pending:
   price=match(p,t,held["code"],"sell")
   if price is None:delayed=1
   else:cash=units*price*side;bids[-1].update(exit=day,net=cash/bids[-1]["spent"]-1);held=pending=None;sold=1
  if bid:
   price=match(p,t,bid["code"],"buy")
   if price:
    held=dict(code=bid["code"],entry_date=day,peer_lock=bid["peer_lock"]);units=cash*side/price;cash=0.0;bought=1;bids[-1].update(entry=day)
   else:missed=1
   bid=None
  positions=[];navv=cash
  if held:
   navv=units*p.mark[t,p.col[held["code"]]]
   if pending:positions.append(pending)
   else:
    x=judge_one(book,m.scores,day,held,bids[-1]["signal"],held["peer_lock"]);positions.append(x)
    if x["action"]=="sell":pending=x;bids[-1].update(exit_signal=day,reason=dict(trail_give=2,max_hold=3,follow=4)[x["rule"]])
  decision=plan(rec,dict(positions=positions,status="ok" if held else "empty"),dict(status="consistent",derived=[held] if held else []),dict(level="ok",block_new=False))
  if decision["buy_code"] and day<END:
   bid=rec["candidates"][0];bids.append(dict(signal=day,code=bid["code"],spent=cash));stat["buys"]+=1
  nav.append(dict(day=day,nav=navv,cash=cash,positions=int(bool(held)),bids=int(bool(bid)),pending=int(bool(pending)),buys=bought,sells=sold,missed=missed,delayed=delayed))
 closed=[v for v in bids if "exit" in v];navd=pd.DataFrame(nav);wins=sum(r["net"]>1e-12 for r in closed)
 res=dict(mode=mode,orders=len(closed),wins=wins,win_pct=100*wins/len(closed) if closed else 0,net_pct=float((navd.nav.iloc[-1]-1)*100),dd_pct=float((1-navd.nav/navd.nav.cummax()).max()*100),stats=dict(stat))
 return res,bids,navd
out={}
allb={};allnav={}
t0=time.time()
for mode in ["baseline","concept","concept_business"]:
 t1=time.time();res,bids,navd=simulate(Market(p,replay=True),Book(p),mode);out[mode]=res;allb[mode]=bids;allnav[mode]=navd
 print(mode,res["orders"],round(res["net_pct"],2),round(res["dd_pct"],2),"time",round(time.time()-t1,1),flush=True)
 if mode!="baseline":
  b0={(r["signal"],r["code"]) for r in allb["baseline"]};bb={(r["signal"],r["code"]) for r in bids};out[mode]["only_vs_baseline"]=len(bb-b0);out[mode]["same_as_baseline"]=len(bb&b0)
(OUT/"summary.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
for mode,bids in allb.items():
 pd.DataFrame(bids).to_csv(OUT/f"orders_{mode}.csv",index=False,encoding="utf-8-sig");allnav[mode].to_csv(OUT/f"nav_{mode}.csv",index=False,encoding="utf-8-sig")
print("DONE",round(time.time()-t0,1))
