# -*- coding: utf-8 -*-
"""V6：D3 中军净额/龙头开板 + D4 题材阶段（行业代理）候选/持仓观察研究。

只读本机研究数据，不改P01。D3/ D4 均以研究证据做事件研究，不做完整组合替换重放。
"""
from __future__ import annotations
import json,pickle,collections,gzip
from pathlib import Path
import numpy as np
import pandas as pd
import validate_v4 as v4

R=v4.R;D=v4.D;A=v4.A
H=R/"data/live/v7/roles/book_history_20261214.json.gz"
DAYS=v4.E/"days.csv"
MF=R/"data/alt/moneyflow.pkl"
LIM=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes());LIMZ=pickle.loads((R/"data/limit/limit_list_z.pkl").read_bytes())
IND=pickle.loads((R/"research/selection_lab/industry_map.pkl").read_bytes())

def opt(g):
    return v4.opt_metrics(g) if len(g) else {"n":0,"net1":None,"net3":None}

def load_waves():
    raw=json.load(gzip.open(H,"rt",encoding="utf-8"));out={}
    for w in raw["waves"]:
        ms=w.get("members") or {}
        out[int(w["wave"])]=dict(confirmed=w.get("confirmed"),leaders=[c for c,m in ms.items() if int(m)&1],mid=[c for c,m in ms.items() if int(m)&2],members=ms)
    return out

def load_mf():
    mf=pickle.loads(MF.read_bytes());out={}
    for day,mp in mf.items():
        for c,v in mp.items():
            out[(day,c)]=float(v.get("net") or 0.0)
    return out

def open_leaders(day,leaders):
    if not leaders:return False,0,0
    u=LIM.get(day,[]);z={x.get("ts_code") for x in LIMZ.get(day,[])}
    opened=set();sealed=set()
    for x in u:
        c=x.get("ts_code")
        if c in leaders:
            if int(x.get("open_times") or 0)>0:opened.add(c)
            else:sealed.add(c)
    for c in leaders:
        if c in z:opened.add(c)
    return bool(opened),len(leaders),len(sealed)

def add_d3_candidate(c,waves,mf):
    rows=[]
    for r in c.itertuples(index=False):
        w=waves.get(int(r.wave)) or {}
        mid=w.get("mid") or [];leaders=w.get("leaders") or []
        nets=[mf.get((r.signal,x)) for x in mid if (r.signal,x) in mf]
        midnet=float(np.sum(nets)) if nets else None
        lo,ln,ls=open_leaders(r.signal,leaders)
        rows.append(dict(wave_mid_n=len(mid),wave_mid_net=midnet,leader_open=lo,leader_n=ln,leader_sealed_n=ls,leader_open_cnt=ln-ls))
    return pd.concat([c.reset_index(drop=True),pd.DataFrame(rows)],axis=1)

def d3_candidate(c):
    # 候选有收益的样本
    u=c[c.eligible_open & c.market_pass].copy();u=u[u.wave_mid_net.notna()]
    out={"coverage":int(len(u)),"base":opt(u),"variants":{}}
    for name,mask in [("mid_net<0",u.wave_mid_net<0),("mid_net_bottom20",u.wave_mid_net<=u.wave_mid_net.quantile(.2)),("mid_net_top20",u.wave_mid_net>=u.wave_mid_net.quantile(.8)),("leader_open",u.leader_open),("leader_open_or_mid<0",u.leader_open|(u.wave_mid_net<0)),("mid<0_and_leader_open",(u.wave_mid_net<0)&u.leader_open)]:
        k=mask.fillna(False);out["variants"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    # 时间切分
    out["splits"]={}
    for tag,lo,hi in [("train_2022_2024","2022","2024"),("review_2025_2026","2025","2026")]:
        g=u[(u.signal.str[:4]>=lo)&(u.signal.str[:4]<=hi)];rec={"base":opt(g)}
        for name,mask in [("mid_net<0",g.wave_mid_net<0),("leader_open",g.leader_open),("mid<0_and_leader_open",(g.wave_mid_net<0)&g.leader_open)]:
            k=mask.fillna(False);rec[name]={"flagged":opt(g[k]),"not":opt(g[~k])}
        out["splits"][tag]=rec
    return out

def d3_holding(c):
    d=pd.read_csv(DAYS);d=d[d["账户"]=="cond-peer-12-4-19-1"].copy();d["收盘观察日"]=d["收盘观察日"].astype(str)
    waves=load_waves();mf=load_mf();pa=v4.price_arrays();pos=pa["pos"];col=pa["col"]
    rows=[]
    for r in d.itertuples(index=False):
        t=pos.get(r.收盘观察日);j=col.get(r.证券);nxt=None
        if t is not None and j is not None and t+1<len(pa["days"]):
            nxt=float(pa["close"][t+1,j]*pa["factor"][t+1,j]/(pa["close"][t,j]*pa["factor"][t,j])-1)
        w=waves.get(int(r.关联编号)) or {};mid=w.get("mid") or []
        nets=[mf.get((r.收盘观察日,x)) for x in mid if (r.收盘观察日,x) in mf];mn=float(np.sum(nets)) if nets else None
        vis=int(r.可见龙头数 or 0);seal=int(r.收盘封板龙头数 or 0)
        rows.append(dict(signal=str(r.买入信号日),code=r.证券,obs=r.收盘观察日,day_no=r.持仓第几日,visible=vis,sealed=seal,leader_open=vis>seal,first_reason=r.首个原因,mid_n=len(mid),mid_net=mn,next_ret=nxt))
    x=pd.DataFrame(rows);u=x[x.next_ret.notna()].copy()
    out={"observations":int(len(x)),"with_next":int(len(u)),"base":v4.stats(u.next_ret),"leader_open_n":int(u.leader_open.sum()),"variants":{}}
    for name,mask in [("leader_open",u.leader_open),("sealed=0",u.sealed==0),("mid_net<0",u.mid_net<0),("leader_open_or_mid<0",u.leader_open|(u.mid_net<0))]:
        k=mask.fillna(False);out["variants"][name]={"flagged":v4.stats(u.loc[k,"next_ret"]),"not":v4.stats(u.loc[~k,"next_ret"])}
    return out

def sector_series(pa):
    codes=pa["codes"];sector=[IND.get(c) for c in codes];pct=pa["pct_chg"] if "pct_chg" in pa else None
    # prices.npz含pct_chg? 若没有用close环比
    if pct is None:
        ret=np.full_like(pa["close"],np.nan);ret[1:]=pa["close"][1:]/pa["close"][:-1]-1
    else:ret=np.asarray(pct)/100.0
    out={}
    for s in sorted(set(x for x in sector if x)):
        js=[j for j,x in enumerate(sector) if x==s]
        if not js:continue
        mean=np.nanmean(ret[:,js],axis=1);out[s]=mean
    return out

def add_d4(c,pa):
    w=pd.DataFrame(json.load(open(R/"artifacts/role_lab_20261213/verified/interaction/wide_20261204.json",encoding="utf-8"))["signals"]);w["day"]=w["day"].astype(str);w=w.drop_duplicates(["day","code"])
    m=c.merge(w[["day","code","sector","sector_ret5"]],left_on=["signal","code"],right_on=["day","code"],how="left")
    sec=sector_series(pa);days=pa["days"];pos=pa["pos"]
    def ret_at(s,t,n):
        arr=sec.get(s)
        if arr is None or t is None:return None
        if t-n+1<0:return None
        seg=arr[t-n+1:t+1];seg=[x for x in seg if np.isfinite(x)]
        if not seg:return None
        return float(np.prod([1+x for x in seg])-1)*100
    vals=[]
    for r in m.itertuples(index=False):
        t=pos.get(r.signal);s=r.sector
        vals.append(dict(sec5=ret_at(s,t,5),sec20=ret_at(s,t,20),sec60=ret_at(s,t,60)))
    return pd.concat([m.reset_index(drop=True),pd.DataFrame(vals)],axis=1)

def d4(c):
    u=c[c.eligible_open & c.market_pass & c.sector.notna()].copy()
    out={"coverage":int(len(u)),"sectors":int(u.sector.nunique()),"base":opt(u),"variants":{}}
    for name,mask in [("sec5>0",u.sec5>0),("sec20>0",u.sec20>0),("sec60>0",u.sec60>0),("sec20_bottom20",u.sec20<=u.sec20.quantile(.2)),("sec20_top20",u.sec20>=u.sec20.quantile(.8)),("sec60_top20",u.sec60>=u.sec60.quantile(.8)),("early_sec5>0_sec20<=median",(u.sec5>0)&(u.sec20<=u.sec20.median())),("hot_sec20_top20",u.sec20>=u.sec20.quantile(.8)),("decline_sec5<0_sec20<0",(u.sec5<0)&(u.sec20<0))]:
        k=mask.fillna(False);out["variants"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    out["splits"]={}
    for tag,lo,hi in [("train_2022_2024","2022","2024"),("review_2025_2026","2025","2026")]:
        g=u[(u.signal.str[:4]>=lo)&(u.signal.str[:4]<=hi)];rec={"base":opt(g)}
        for name,mask in [("sec20_top20",g.sec20>=g.sec20.quantile(.8)),("sec20_bottom20",g.sec20<=g.sec20.quantile(.2)),("sec60_top20",g.sec60>=g.sec60.quantile(.8)),("early",(g.sec5>0)&(g.sec20<=g.sec20.median()))]:
            k=mask.fillna(False);rec[name]={"flagged":opt(g[k]),"not":opt(g[~k])}
        out["splits"][tag]=rec
    return out

def main():
    pa=v4.price_arrays();c=v4.add_returns(v4.candidate_frame(),pa);c=v4.add_d9(c,pa)
    dec=pd.read_csv(v4.E/"decisions.csv");dec=dec[dec.source=="peer"].copy();dec["signal"]=dec.signal.astype(str);dec["code"]=dec.code.astype(str);c=c.merge(dec[["signal","code","wave","confirmed"]],on=["signal","code"],how="left")
    waves=load_waves();mf=load_mf()
    c3=add_d3_candidate(c,waves,mf)
    out={"version":"v6","generated_at":"2026-12-15","D3_candidate":d3_candidate(c3),"D3_holding":d3_holding(c3),"D4":d4(add_d4(c3,pa))}
    A.mkdir(parents=True,exist_ok=True);(A/"v6_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

if __name__=="__main__":main()
