# -*- coding: utf-8 -*-
"""研究：P01 角色单仓（12/4/19）叠加业务相关过滤的回测对比；结论：过滤未触发，与基线完全一致。
- 基线：verify_online 同款逐日回放（96笔，+1255.99%）。
- 实验：候选进入 plan 前，要求候选至少一个 rising 概念与公司业务相关（business_filter 口径）；不改变 P01 参数/生产代码。
- 注意：business_filter 用 2026-12-15 Tushare 快照（主营/行业/当前市值/当前THS成员），历史回测存在前视，结果仅作方向参考。
"""
from __future__ import annotations
import json,math,time
from collections import defaultdict
from pathlib import Path
import numpy as np,pandas as pd
from math import sqrt
from research.p01.verify_online import panel, match, START, END
from research.p01.business_filter import Data
from engine.v7_peer import Book
from online.p01.roles_market import Market
from online.p01.roles_pick import choose
from online.p01.roles_exit import judge_one, plan
from config import roles_online as rule
from config.fees import round_trip_pct
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/"artifacts/p01_business_backtest";OUT.mkdir(parents=True,exist_ok=True)
data=Data()
def biz_for(nm):
    try:return set(data.classify(nm)["biz"])
    except Exception:return set()
BIZ={}
def allowed(cand):
    concepts=cand.get("concepts") or []
    if not concepts:
        return True  # 无概念成员观察（早期/非多头），业务过滤不适用，保持基线
    for nm in concepts:
        if nm not in BIZ:BIZ[nm]=biz_for(nm)
        if cand["code"] in BIZ[nm]:return True
    return False
def simulate(m,book,mode="baseline",allowed_fn=None):
    p=m.p;side=sqrt(1-round(round_trip_pct(1_000_000),8)/100)
    bids=[];nav=[];held=pending=bid=None;cash,units=1.0,0.0
    stat=defaultdict(int);biz_days=defaultdict(int)
    for t in range(p.pos[START],len(p.days)):
        day=p.days[t]
        rec,_,base=choose(m,book,day,details=False)
        if mode!="baseline":
            allc=list(rec.get("all_candidates") or [])
            kept=[c for c in allc if allowed_fn(c)]
            if not kept and rec.get("candidates"):
                kept=[c for c in rec["candidates"] if allowed_fn(c)]
            stat["cand_total"]+=len(allc);stat["cand_kept"]+=len(kept);stat["cand_dropped"]+=len(allc)-len(kept)
            if allc and kept and allc[0]["code"]!=kept[0]["code"]:stat["top_changed"]+=1
            if allc and not kept:stat["empty_days"]+=1
            rec["candidates"]=kept[:10];rec["all_candidates"]=kept;rec["n_candidates"]=len(kept)
        sold=bought=missed=delayed=0
        if pending:
            price=match(p,t,held["code"],"sell")
            if price is None:delayed=1
            else:
                cash=units*price*side;bids[-1].update(exit=day,net=cash/bids[-1]["spent"]-1);held=pending=None;sold=1
        if bid:
            price=match(p,t,bid["code"],"buy")
            if price:
                held=dict(code=bid["code"],entry_date=day,peer_lock=bid["peer_lock"])
                units=cash*side/price;cash=0.0;bought=1;bids[-1].update(entry=day)
            else:missed=1
            bid=None
        positions=[];navv=cash
        if held:
            navv=units*p.mark[t,p.col[held["code"]]]
            if pending:positions.append(pending)
            else:
                x=judge_one(book,m.scores,day,held,bids[-1]["signal"],held["peer_lock"]);positions.append(x)
                if x["action"]=="sell":
                    pending=x;bids[-1].update(exit_signal=day,reason=dict(trail_give=2,max_hold=3,follow=4)[x["rule"]])
        decision=plan(rec,dict(positions=positions,status="ok" if held else "empty"),dict(status="consistent",derived=[held] if held else []),dict(level="ok",block_new=False))
        if decision["buy_code"] and day<END:
            bid=rec["candidates"][0];bids.append(dict(signal=day,code=bid["code"],spent=cash))
            if mode!="baseline":
                stat["buys"]+=1;stat["top_has_biz"]+=int(allowed_fn(bid))
        nav.append(dict(day=day,nav=navv,cash=cash,positions=int(bool(held)),bids=int(bool(bid)),pending=int(bool(pending)),buys=bought,sells=sold,missed=missed,delayed=delayed))
    closed=[v for v in bids if "exit" in v]
    navd=pd.DataFrame(nav);wins=sum(r["net"]>1e-12 for r in closed)
    res=dict(mode=mode,orders=len(closed),wins=wins,win_pct=100*wins/len(closed) if closed else 0,net_pct=float((navd.nav.iloc[-1]-1)*100),dd_pct=float((1-navd.nav/navd.nav.cummax()).max()*100),stats=dict(stat))
    return res,bids,navd
t0=time.time();p=panel();book=Book(p);print("panel/book",round(time.time()-t0,1),flush=True)
res0,bids0,nav0=simulate(Market(p,replay=True),book,"baseline");print("baseline",res0["orders"],round(res0["net_pct"],2),round(res0["dd_pct"],2),flush=True)
t1=time.time();res1,bids1,nav1=simulate(Market(p,replay=True),book,"business",allowed);print("business",res1["orders"],round(res1["net_pct"],2),round(res1["dd_pct"],2),"time",round(time.time()-t1,1),flush=True)
# compare orders
b0={(r["signal"],r["code"]):r for r in bids0};b1={(r["signal"],r["code"]):r for r in bids1}
same=set(b0)&set(b1);only0=set(b0)-set(b1);only1=set(b1)-set(b0)
out=dict(baseline=res0,business=res1,only_baseline=len(only0),only_business=len(only1),same=len(same),only_baseline_rows=[dict(signal=b0[k]["signal"],code=b0[k]["code"],net=round(b0[k].get("net",0)*100,2)) for k in sorted(only0)],only_business_rows=[dict(signal=b1[k]["signal"],code=b1[k]["code"],net=round(b1[k].get("net",0)*100,2)) for k in sorted(only1)],business_concepts_used=len(BIZ))
(OUT/"summary.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
pd.DataFrame(bids0).to_csv(OUT/"orders_baseline.csv",index=False,encoding="utf-8-sig")
pd.DataFrame(bids1).to_csv(OUT/"orders_business.csv",index=False,encoding="utf-8-sig")
nav0.to_csv(OUT/"nav_baseline.csv",index=False,encoding="utf-8-sig");nav1.to_csv(OUT/"nav_business.csv",index=False,encoding="utf-8-sig")
print({k:v for k,v in out.items() if k not in ("only_baseline_rows","only_business_rows","baseline","business")})
