# -*- coding: utf-8 -*-
"""诊断 388/346 业务概念扩展回测为何变差：交易贡献、被剔除赢家、替换、集中度、概念门/业务过滤原因。"""
import json,pickle,statistics,collections
from pathlib import Path
import numpy as np,pandas as pd
from research.p01.business_filter import Data
R=Path(__file__).resolve().parents[2];A=R/"artifacts/p01_business_388_backtest";OUT=R/"artifacts/p01_business_388_diagnosis";OUT.mkdir(exist_ok=True)
rows=json.loads((R/"distillation/analysis/business_elastic_250/business_position_tickets.json").read_text(encoding="utf-8"));valid=[x["name"] for x in rows if x["status"]=="ok"]
data=Data();full=pickle.loads((R/"data/ths/ths_daily_full.pkl").read_bytes());name_to_code={}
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
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False);ZD=[str(x) for x in Z["days"]];ZC=[str(x) for x in Z["codes"]];ZP={d:i for i,d in enumerate(ZD)};ZCP={c:i for i,c in enumerate(ZC)};ZPCT=Z["pct_chg"]
for nm in construct:
 cols=[ZCP[c] for c in data.CM.get(nm,()) if c in ZCP]
 if cols:
  ret=np.nanmean(ZPCT[:,cols],axis=1);series[nm]=(f"constructed:{nm}",dict(dates=ZD,close=(np.cumprod(1+np.nan_to_num(ret))*100).tolist(),name=nm))
# use dates from ths full; bull by date for all dates in orders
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
def reasons(code,day):
 concepts=code_concepts.get(code,[]);bull=[nm for nm in concepts if nm in bull_by_day.get(day,set())]
 if not concepts:return "no_current_concept",bull
 if not bull:return "no_bullish_concept",bull
 if not any(code in biz(nm) for nm in bull):return "not_business",bull
 return "allowed",bull
base=pd.read_csv(A/"orders_baseline.csv",dtype={"signal":str,"entry":str,"exit":str});ca=pd.read_csv(A/"orders_concept.csv",dtype={"signal":str,"entry":str,"exit":str});cb=pd.read_csv(A/"orders_concept_business.csv",dtype={"signal":str,"entry":str,"exit":str})
def key(df):return {(str(r.signal),str(r.code)):r for r in df.itertuples()}
K0,KA,KB=key(base),key(ca),key(cb)
closed0=base[base.status=="已平仓"] if "status" in base else base[base.net.notna()]
print("orders",len(base),len(ca),len(cb),"closed",len(closed0),int(ca.net.notna().sum()),int(cb.net.notna().sum()))
# baseline trades by filter outcome
recs=[]
for r in base.itertuples():
 sig=str(r.signal);code=str(r.code);net=float(r.net) if pd.notna(r.net) else np.nan;rs,bull=reasons(code,sig);inA=(sig,code) in KA;inB=(sig,code) in KB
 recs.append(dict(signal=sig,code=code,net=net,entry=str(r.entry),exit=str(r.exit),reason=rs,inA=inA,inB=inB,n_bull=len(bull),concepts="、".join(code_concepts.get(code,[])[:5])))
df=pd.DataFrame(recs)
# account for A/B orders not baseline
extraA=[(k,r) for k,r in KA.items() if k not in K0];extraB=[(k,r) for k,r in KB.items() if k not in K0]
# compare baseline trades allowed vs rejected by A/B
def stat(sub):
 sub=sub[sub.net.notna()];n=len(sub)
 if not n:return dict(n=0)
 return dict(n=n,wins=int((sub.net>0).sum()),win=round(100*(sub.net>0).mean(),1),avg=round(100*sub.net.mean(),2),median=round(100*sub.net.median(),2),sum_net=round(100*sub.net.sum(),1),best=round(100*sub.net.max(),1),worst=round(100*sub.net.min(),1))
print("baseline all",stat(df));print("baseline inA",stat(df[df.inA]),"notA",stat(df[~df.inA]));print("baseline inB",stat(df[df.inB]),"notB",stat(df[~df.inB]))
print("reason counts",df[df.net.notna()].reason.value_counts().to_dict(),"by reason net",df[df.net.notna()].groupby("reason").net.agg(["count","sum","mean"]).round(3).to_dict("index"))
print("top baseline");print(df[df.net.notna()].sort_values("net",ascending=False).head(12)[["signal","code","net","entry","exit","reason","inA","inB"]].to_string(index=False))
# A vs B differences
onlyA=[k for k in KA if k not in KB];onlyB=[k for k in KB if k not in KA]
print("A-only vs B",len(onlyA),stat(pd.DataFrame([dict(net=KA[k].net) for k in onlyA])),"B-only",len(onlyB),stat(pd.DataFrame([dict(net=KB[k].net) for k in onlyB])))
# top trades each
for nm,dfx in [("baseline",base),("concept",ca),("concept_business",cb)]:
 q=dfx[dfx.net.notna()].sort_values("net",ascending=False);print("TOP",nm,[(str(r.signal),str(r.code),round(100*r.net,1)) for r in q.head(8).itertuples()]);print("EX3",nm,round(100*(q.net.sum()-q.net.head(3).sum()),1),"SUM",round(100*q.net.sum(),1),"N",len(q))
# year stats from navs
navs={n:pd.read_csv(A/f"nav_{n}.csv") for n in ["baseline","concept","concept_business"]}
for n,q in navs.items():
 q["year"]=q.day.astype(str).str[:4];last=q.groupby("year").nav.last();print("YEARS",n,{y:round((v-1)*100,1) for y,v in last.items()})
print("EXPOSURE",{n:round(q.positions.mean(),3) for n,q in navs.items()})
# decisions features for baseline trades
D=pd.read_csv(R/"artifacts/role_lab_20261213/verified/interaction/conditioned/evidence/decisions.csv",dtype={"signal":str});D["code"]=D["code"].astype(str)
join=D.merge(df,left_on=["signal","code"],right_on=["signal","code"],how="inner")
print("joined",len(join))
for col in ["strong","leader","weak","rank","signal_pct","group_mean","role"]:
 print(col,join.groupby("inA")[col].mean().round(2).to_dict() if col!="strong" and col!="leader" and col!="weak" else join.groupby("inA")[col].mean().round(3).to_dict())
out=dict(baseline=stat(df),inA=stat(df[df.inA]),notA=stat(df[~df.inA]),inB=stat(df[df.inB]),notB=stat(df[~df.inB]),reasons=df[df.net.notna()].reason.value_counts().to_dict(),reason_stats=df[df.net.notna()].groupby("reason").net.agg(["count","sum","mean"]).round(4).to_dict("index"),top_baseline=df[df.net.notna()].sort_values("net",ascending=False).head(15).to_dict("records"),extraA=len(extraA),extraB=len(extraB),onlyA=len(onlyA),onlyB=len(onlyB))
(OUT/"diagnosis.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8");df.to_csv(OUT/"baseline_trade_filter_reasons.csv",index=False,encoding="utf-8-sig")
