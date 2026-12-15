# -*- coding: utf-8 -*-
"""V4候选假设验证：D1多UP风险共识、D9放量/缩量过左峰、D11涨停/炸板/连板温度。

只读本机研究数据，不改P01。候选样本来自角色单仓研究证据：
peer 候选511条（188个信号日），实际拟买96条。D10因缺少汇金/国家队持仓或申赎数据，只做数据可行性检查。
"""
from __future__ import annotations
import json,pickle,collections,math
from datetime import datetime,timezone,timedelta
from pathlib import Path
import numpy as np
import pandas as pd

R=Path(__file__).resolve().parents[2];D=R/"distillation";A=D/"analysis"
C=timezone(timedelta(hours=8))
E=R/"artifacts/role_lab_20261213/verified/interaction/conditioned/evidence"
PRICES=R/"artifacts/subjective/roles_20261213/prices.npz"
ORDERS=E/"cond-peer-12-4-19-1/orders.csv"
COST=0.0036908
UPS={"3546929266952873":"擒龙先生","11430504":"来去由心","1593359860":"牛散赵哥","3706972811561025":"土豆看财报","471949556":"海螺复盘","3706966528494365":"_向阳阳阳阳","1124741569":"股林盟主_","625315686":"桃哥复盘-","95391373":"陈小群o","415328137":"财经导师大将之风","1730633213":"新晋作手"}
STAGES=["冰点","退潮","分歧","高潮","修复","反弹"]
ACTIONS=["低吸","不追","兑现","休息","降仓","控仓","进攻","加仓","减仓","跑路"]
RISK_STAGES={"冰点","退潮"}
RISK_ACTIONS={"不追","兑现","减仓","跑路"}
POS_STAGES={"修复","反弹"}
POS_ACTIONS={"低吸","进攻","加仓"}

def stats(xs):
    xs=[float(x) for x in xs if x is not None and np.isfinite(x)]
    if not xs:return None
    return dict(n=len(xs),mean=round(float(np.mean(xs)),3),median=round(float(np.median(xs)),3),win=round(float(np.mean([x>0 for x in xs])*100),1))

def net(r):return (1+r)*(1-COST)-1 if r is not None and np.isfinite(r) else None

def video_daily():
    rows=[];by_day=collections.defaultdict(lambda: {"ups":set(),"risk_ups":set(),"stage_risk_ups":set(),"action_risk_ups":set(),"pos_ups":set(),"videos":0})
    for uid,up in UPS.items():
        for fp in (D/"data/videos"/uid).glob("*.json"):
            d=json.loads(fp.read_text(encoding="utf-8"));dt=datetime.fromtimestamp(d["pubdate"],C).strftime("%Y%m%d") if d.get("pubdate") else ""
            if not dt or not ("20220101"<=dt<="20261214"):continue
            txt=(d.get("title") or "")+" "+(d.get("transcript") or "")+" "+" ".join(x.get("text") or "" for x in (d.get("frames") or []))
            st=[x for x in STAGES if x in txt];ac=[x for x in ACTIONS if x in txt]
            r=by_day[dt];r["videos"]+=1;r["ups"].add(up)
            if any(x in RISK_STAGES for x in st):r["stage_risk_ups"].add(up)
            if any(x in RISK_ACTIONS for x in ac):r["action_risk_ups"].add(up)
            if any(x in RISK_STAGES for x in st) or any(x in RISK_ACTIONS for x in ac):r["risk_ups"].add(up)
            if any(x in POS_STAGES for x in st) or any(x in POS_ACTIONS for x in ac):r["pos_ups"].add(up)
    out={}
    for dt,r in by_day.items():
        n=len(r["ups"]);out[dt]=dict(date=dt,n_ups=n,videos=r["videos"],risk_ups=len(r["risk_ups"]),stage_risk_ups=len(r["stage_risk_ups"]),action_risk_ups=len(r["action_risk_ups"]),pos_ups=len(r["pos_ups"]),risk_ratio=round(len(r["risk_ups"])/n,3) if n else None,pos_ratio=round(len(r["pos_ups"])/n,3) if n else None)
    return out

def load_limit():
    lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
    zmap=pickle.loads((R/"data/limit/limit_list_z.pkl").read_bytes())
    dmap=pickle.loads((R/"data/limit/limit_list_d.pkl").read_bytes())
    out={}
    for day,rows in lim.items():
        u=[x for x in rows if x.get("limit")=="U"];z=zmap.get(day,[]);d=dmap.get(day,[])
        times=[int(x.get("limit_times") or 1) for x in u]
        out[day]=dict(limit_up=len(u),broken=len(z),limit_down=len(d),max_board=max(times) if times else 0,n2plus=sum(1 for x in times if x>=2),n3plus=sum(1 for x in times if x>=3),broken_rate=round(len(z)/(len(u)+len(z)),3) if (len(u)+len(z)) else None,seal_rate=round(len(u)/(len(u)+len(z)),3) if (len(u)+len(z)) else None)
    return out

def price_arrays():
    z=np.load(PRICES,allow_pickle=False);days=[str(x) for x in z["days"]];codes=[str(x) for x in z["codes"]]
    return dict(days=days,codes=codes,pos={d:i for i,d in enumerate(days)},col={c:j for j,c in enumerate(codes)},open=z["open"],close=z["close"],high=z["high"],low=z["low"],pre_close=z["pre_close"],amount=z["amount"],factor=z["factor"],pct_chg=z["pct_chg"],valid=z["valid"],seasoned=z["seasoned"],buy=z["buy"] if "buy" in z.files else None)

def candidate_frame():
    dec=pd.read_csv(E/"decisions.csv");dec=dec[dec.source=="peer"].copy();dec["signal"]=dec.signal.astype(str);dec["next_day"]=dec.next_day.astype(str)
    ctx=json.load(open(A/"context_daily.json",encoding="utf-8"));vd=video_daily();lim=load_limit()
    rows=[]
    for r in dec.itertuples(index=False):
        c=ctx.get(r.signal) or {};v=vd.get(r.signal) or {};l=lim.get(r.signal) or {}
        rows.append(dict(signal=r.signal,next_day=r.next_day,code=r.code,eligible_open=bool(r.eligible_open),first_0=bool(r.first_0),action_0=r.action_0,rank=int(r.rank),signal_pct=float(r.signal_pct),sent=c.get("sent"),limit_up=l.get("limit_up"),broken=l.get("broken"),limit_down=l.get("limit_down"),regime=c.get("regime"),market_pass=bool(c.get("sent") is not None and c.get("limit_up") is not None and c.get("sent")>=40 and c.get("limit_up")>=50),n_ups=v.get("n_ups",0),risk_ups=v.get("risk_ups",0),stage_risk_ups=v.get("stage_risk_ups",0),action_risk_ups=v.get("action_risk_ups",0),pos_ups=v.get("pos_ups",0),risk_ratio=v.get("risk_ratio"),max_board=l.get("max_board"),n2plus=l.get("n2plus"),n3plus=l.get("n3plus"),broken_rate=l.get("broken_rate"),seal_rate=l.get("seal_rate")))
    return pd.DataFrame(rows)

def add_returns(c,pa):
    days=pa["days"];pos=pa["pos"];col=pa["col"];out1=[];out3=[];o1=[];o3=[]
    for r in c.itertuples(index=False):
        j=col.get(r.code);t1=pos.get(r.next_day);t=pos.get(r.signal)
        if j is None or t1 is None:
            out1.append(None);out3.append(None);o1.append(None);o3.append(None);continue
        entry=pa["open"][t1,j]*pa["factor"][t1,j]
        if not r.eligible_open or not np.isfinite(entry) or entry<=0:
            out1.append(None);out3.append(None);o1.append(None);o3.append(None);continue
        cl=pa["close"][t1,j]*pa["factor"][t1,j]
        r1=cl/entry-1 if np.isfinite(cl) else None
        t3=min(t1+2,len(days)-1);conf=pa["close"][t3,j]*pa["factor"][t3,j]
        r3=conf/entry-1 if np.isfinite(conf) else None
        out1.append(r1);out3.append(r3);o1.append(net(r1));o3.append(net(r3))
    c=c.copy();c["ret1"]=out1;c["ret3"]=out3;c["net1"]=o1;c["net3"]=o3
    return c

def add_d9(c,pa):
    days=pa["days"];pos=pa["pos"];col=pa["col"];out=[]
    for r in c.itertuples(index=False):
        j=col.get(r.code);t=pos.get(r.signal)
        if j is None or t is None or t<61:
            out.append({});continue
        cl=pa["close"][t-60:t,j];hi=pa["high"][t-60:t,j];am=pa["amount"][t-5:t,j]
        cl120=pa["close"][max(0,t-120):t,j];hi120=pa["high"][max(0,t-120):t,j]
        peak=float(np.nanmax(cl)) if np.isfinite(cl).any() else float("nan")
        peakh=float(np.nanmax(hi)) if np.isfinite(hi).any() else float("nan")
        peak120=float(np.nanmax(cl120)) if np.isfinite(cl120).any() else float("nan")
        peakh120=float(np.nanmax(hi120)) if np.isfinite(hi120).any() else float("nan")
        close=float(pa["close"][t,j]);high=float(pa["high"][t,j]);amt=float(pa["amount"][t,j]);m=float(np.nanmean(am)) if np.isfinite(am).any() else float("nan")
        vr=amt/m if np.isfinite(m) and m>0 else float("nan")
        out.append(dict(left_peak_60=peak,left_peak_high_60=peakh,left_peak_120=peak120,left_peak_high_120=peakh120,close=close,high=high,break_close=bool(np.isfinite(peak) and close>peak),break_high=bool(np.isfinite(peakh) and high>peakh),break_close_120=bool(np.isfinite(peak120) and close>peak120),break_high_120=bool(np.isfinite(peakh120) and high>peakh120),break_dist=round(close/peak-1,5) if np.isfinite(peak) and peak>0 else None,vol_ratio=round(vr,3) if np.isfinite(vr) else None,amount=amt))
    return pd.concat([c.reset_index(drop=True),pd.DataFrame(out)],axis=1)

def opt_metrics(g):
    return dict(n=len(g),net1=stats(g.get("net1")),net3=stats(g.get("net3")),gross1=stats(g.get("ret1")),gross3=stats(g.get("ret3")))

def evaluate(c,orders=None):
    uni=c[c.eligible_open & c.market_pass].copy()
    out={"candidates_total":int(len(c)),"eligible_open":int(c.eligible_open.sum()),"market_pass_eligible":int(len(uni)),"base":opt_metrics(uni)}
    # D1 variants
    d1={}
    for name,mask in [
        ("risk_ups>=2",uni.risk_ups>=2),("risk_ups>=3",uni.risk_ups>=3),("risk_ratio>=0.5",uni.risk_ratio>=0.5),("stage_risk>=1",uni.stage_risk_ups>=1),("stage_risk>=2",uni.stage_risk_ups>=2),("stage_risk_ratio>=0.5",(uni.stage_risk_ups/uni.n_ups.replace(0,np.nan))>=0.5),("action_risk>=2",uni.action_risk_ups>=2),("risk_ups>=2_and_n>=3",(uni.risk_ups>=2)&(uni.n_ups>=3)),("pos_ups>=2",uni.pos_ups>=2)]:
        sub=uni[mask];base=opt_metrics(uni[~mask])
        d1[name]={"flagged":opt_metrics(sub),"not_flagged":base,"delta_net1":round((sub.net1.mean()-base["net1"]["mean"]),3) if len(sub) and base["net1"] else None}
    out["D1"]={"coverage":int((uni.n_ups>=2).sum()),"variants":d1}
    # D1 by sent bucket
    d1b={}
    for b,lo,hi in [("sent_low",-1e9,40),("sent_mid",40,70),("sent_high",70,1e9)]:
        g=uni[(uni.sent>=lo)&(uni.sent<hi)]
        d1b[b]={"all":opt_metrics(g),"risk>=2":opt_metrics(g[g.risk_ups>=2]),"not":opt_metrics(g[g.risk_ups<2]),"stage_risk>=1":opt_metrics(g[g.stage_risk_ups>=1])}
    out["D1_by_sent"]=d1b
    # D9
    d9={}
    for name,mask in [
        ("break_close",uni.break_close),("break_high",uni.break_high),("break_close_120",uni.break_close_120),("break_high_120",uni.break_high_120),("breakoout_vol>=1.5",uni.break_close&(uni.vol_ratio>=1.5)),("breakout_vol>=2",uni.break_close&(uni.vol_ratio>=2)),("breakout_vol<1.1",uni.break_close&(uni.vol_ratio<1.1)),("vol>=1.5",uni.vol_ratio>=1.5),("breakout_vol<2",uni.break_close&(uni.vol_ratio<2))]:
        d9[name]={"flagged":opt_metrics(uni[mask]),"not":opt_metrics(uni[~mask])}
    out["D9"]={"coverage":int(uni.vol_ratio.notna().sum()),"base_vol":{k:round(float(v),3) for k,v in uni.vol_ratio.describe(percentiles=[.1,.25,.5,.75,.9]).to_dict().items() if k in ["count","mean","10%","25%","50%","75%","90%"]},"variants":d9}
    # D11
    d11={}
    for name,mask in [
        ("broken_rate>=0.30",uni.broken_rate>=0.30),("broken_rate>=0.34",uni.broken_rate>=0.34),("broken_rate<=0.19",uni.broken_rate<=0.19),("broken>=30",uni.broken>=30),("max_board>=8",uni.max_board>=8),("max_board>=10",uni.max_board>=10),("max_board<=5",uni.max_board<=5),("n2plus>=20",uni.n2plus>=20),("n2plus<=12",uni.n2plus<=12),("n3plus>=8",uni.n3plus>=8),("limit_up>=80",uni.limit_up>=80),("limit_up>=100",uni.limit_up>=100),("limit_up>=50_and_<80",(uni.limit_up>=50)&(uni.limit_up<80))]:
        d11[name]={"flagged":opt_metrics(uni[mask]),"not":opt_metrics(uni[~mask])}
    out["D11"]={"base":{col:{"mean":round(float(uni[col].mean()),3),"median":round(float(uni[col].median()),3)} for col in ["sent","limit_up","broken","broken_rate","max_board","n2plus"]},"variants":d11}
    # 时间切分：2022-2024训练段 / 2025-2026检验段（仅描述，不用于选参）
    splits={}
    for tag,lo,hi in [("train_2022_2024","2022","2024"),("review_2025_2026","2025","2026")]:
        g=uni[(uni.signal.str[:4]>=lo)&(uni.signal.str[:4]<=hi)]
        rec={"base":opt_metrics(g)}
        for name,mask in [("D1_risk>=2",g.risk_ups>=2),("D1_stage>=1",g.stage_risk_ups>=1),("D9_break_close",g.break_close),("D9_break_vol>=1.5",g.break_close&(g.vol_ratio>=1.5)),("D11_limit_up>=80",g.limit_up>=80),("D11_max_board>=10",g.max_board>=10),("D11_broken>=30",g.broken>=30),("D11_broken_rate>=0.34",g.broken_rate>=0.34)]:
            rec[name]={"flagged":opt_metrics(g[mask]),"not":opt_metrics(g[~mask])}
        splits[tag]=rec
    out["splits"]=splits
    # D1+D11 combined
    comb={}
    for name,mask in [("stage_risk>=1_and_broken>=0.30",(uni.stage_risk_ups>=1)&(uni.broken_rate>=0.30)),("stage_risk>=1_and_limit_up>=80",(uni.stage_risk_ups>=1)&(uni.limit_up>=80)),("stage_risk>=1_or_broken>=0.34",(uni.stage_risk_ups>=1)|(uni.broken_rate>=0.34))]:
        comb[name]={"flagged":opt_metrics(uni[mask]),"not":opt_metrics(uni[~mask])}
    out["combined"]=comb
    # selected 96 actual orders
    if orders is not None:
        o=orders.copy();o["signal"]=o.signal.astype(str);o["code"]=o.code.astype(str)
        m=o.merge(c,on=["signal","code"],how="left",suffixes=("","_c"))
        sel={"n":int(len(m)),"matched":int(m.risk_ups.notna().sum()),"coverage_label":int((m.n_ups>=2).sum()),"base":stats(m.net), "by_risk":{}}
        for name,mask in [("risk>=2",m.risk_ups>=2),("stage_risk>=1",m.stage_risk_ups>=1),("breakout_vol>=1.5",m.break_close&(m.vol_ratio>=1.5)),("broken_rate>=0.30",m.broken_rate>=0.30),("max_board>=8",m.max_board>=8),("limit_up>=80",m.limit_up>=80)]:
            sel["by_risk"][name]={"flagged":stats(m.loc[mask,"net"]),"not":stats(m.loc[~mask,"net"])}
        out["selected96"]=sel
    return out

def main():
    pa=price_arrays();c=add_returns(candidate_frame(),pa);c=add_d9(c,pa)
    orders=pd.read_csv(ORDERS);orders=orders[orders.status=="已平仓"] if "status" in orders.columns else orders
    out=evaluate(c,orders)
    out["data"]={"candidates":len(c),"candidate_days":int(c.signal.nunique()),"selected":len(orders),"prices_days":len(pa["days"]),"prices_last":pa["days"][-1]}
    # D10 feasibility
    out["D10"]={"status":"not_tested","reason":"本机没有汇金/国家队持仓、ETF申赎或可追溯卖出数据；industry_etf_share只有行业ETF份额，不能等同汇金买卖；不伪造结果。","needed":"中央汇金/证金持仓或宽基ETF份额/申赎、公告或龙虎榜席位数据"}
    A.mkdir(parents=True,exist_ok=True);(A/"v4_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

if __name__=="__main__":main()
