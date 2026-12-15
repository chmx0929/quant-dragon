# -*- coding: utf-8 -*-
"""V7：D13 指数/成交额/主线轮动市场门增量验证（+D5分钟数据可行性）。只读研究，不改P01。"""
from __future__ import annotations
import json,pickle
from pathlib import Path
import numpy as np
import pandas as pd
import validate_v4 as v4
import validate_v6 as v6

R=v4.R;D=v4.D;A=v4.A

def daily_features(pa):
    days=pa["days"];n=len(days);amount=pa["amount"];valid=pa["valid"]
    total=np.full(n,np.nan)
    for t in range(n):
        ok=valid[t]&np.isfinite(amount[t])&(amount[t]>0)
        if ok.any():total[t]=float(np.nansum(amount[t][ok]))
    amt_ratio=np.full(n,np.nan);amt_chg5=np.full(n,np.nan)
    for t in range(n):
        if np.isfinite(total[t]) and t>=5:
            prev=total[t-5:t];prev=prev[np.isfinite(prev)]
            if len(prev)==5 and prev.mean()>0:amt_ratio[t]=total[t]/prev.mean()
        if np.isfinite(total[t]) and t>=20:
            prev=total[t-20:t];prev=prev[np.isfinite(prev)]
            if len(prev)==20 and prev.mean()>0:amt_chg5[t]=total[t]/prev.mean()
    sec=v6.sector_series(pa);names=sorted(sec);S=np.array([sec[k] for k in names]).T # days x sectors
    C=np.cumprod(1+np.nan_to_num(S,nan=0.0),axis=0)
    def ret(t,k):
        if t<k:return np.full(S.shape[1],np.nan)
        out=C[t]/C[t-k]-1;out[~np.isfinite(S[t-k:t+1]).all(axis=0)]=np.nan;return out
    rows={}
    for t in range(n):
        r5=ret(t,5);r20=ret(t,20);r60=ret(t,60)
        def stats(x,top=True):
            x=x[np.isfinite(x)];return (float(np.max(x)) if top else float(np.mean(x))) if len(x) else None
        top5=stats(r5);top20=stats(r20);top60=stats(r60)
        disp20=float(np.nanstd(r20)) if np.isfinite(r20).sum()>1 else None
        breadth20=float(np.mean(r20[np.isfinite(r20)]>0)) if np.isfinite(r20).sum() else None
        rot=None
        if t>=5:
            a=r5;b=ret(t-5,5) if t>=10 else None
            if b is None: b=ret(t-5,5)
            ok=np.isfinite(a)&np.isfinite(b)
            if ok.sum()>=5:
                ra=pd.Series(a[ok]).rank().to_numpy();rb=pd.Series(b[ok]).rank().to_numpy()
                if ra.std()>0 and rb.std()>0:rot=float(1-np.corrcoef(ra,rb)[0,1])
        rows[days[t]]=dict(amt_ratio=amt_ratio[t],amt_chg5=amt_chg5[t],top5=top5,top20=top20,top60=top60,disp20=disp20,breadth20=breadth20,rotation=rot)
    return pd.DataFrame([dict(signal=k,**v) for k,v in rows.items()])

def candidate(m):
    ctx=json.load(open(A/"context_daily.json",encoding="utf-8"))
    rows=[]
    for r in m.itertuples(index=False):
        c=ctx.get(r.signal) or {}
        rows.append(dict(idx=getattr(r,"index",None),idx_close=c.get("close"),ma7=c.get("ma7"),ma20=c.get("ma20"),ma56=c.get("ma56"),idx_regime=c.get("regime"),ret5=c.get("ret5")))
    return pd.concat([m.reset_index(drop=True),pd.DataFrame(rows)],axis=1)

def opt(g):return v4.opt_metrics(g) if len(g) else {"n":0,"net1":None,"net3":None}

def account(c,keep_name,cond):
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"].copy();o["signal"]=o.signal.astype(str);o["code"]=o.code.astype(str);m=o.merge(c,on=["signal","code"],how="left",suffixes=("","_c"))
    keep=cond(m).fillna(False);g=m[keep];w=(1+g.net).cumprod();return dict(n=len(g),net_pct=round(float((w.iloc[-1]-1)*100),2) if len(w) else 0,dd_pct=round(float((1-w/w.cummax()).max()*100),2) if len(w) else 0,win_pct=round(float((g.net>0).mean()*100),1) if len(g) else None,skipped=int((~keep).sum()))

def main():
    pa=v4.price_arrays();c=v4.add_returns(v4.candidate_frame(),pa);c=add_features(c,pa)
    c=c.reset_index(drop=True);u=c[c.eligible_open & c.market_pass].copy().reset_index(drop=True)
    out={"coverage":int(len(u)),"base":opt(u),"D13":{},"splits":{},"account":{},"D5":{}}
    variants=[
      ("above_ma20",u.idx_close>u.ma20),("below_ma20",u.idx_close<u.ma20),("ma_bull",(u.ma7>u.ma20)&(u.ma20>u.ma56)),("regime_bear",u.idx_regime=="bear"),("ret5>0",u.ret5>0),("ret5<0",u.ret5<0),
      ("amt_ratio>=1.2",u.amt_ratio>=1.2),("amt_ratio<=0.8",u.amt_ratio<=0.8),("amt_ratio_top20",u.amt_ratio>=u.amt_ratio.quantile(.8)),("amt_ratio_bottom20",u.amt_ratio<=u.amt_ratio.quantile(.2)),
      ("top20_top20",u.top20>=u.top20.quantile(.8)),("top20_bottom20",u.top20<=u.top20.quantile(.2)),("disp20_top20",u.disp20>=u.disp20.quantile(.8)),("disp20_bottom20",u.disp20<=u.disp20.quantile(.2)),("breadth20_high",u.breadth20>=u.breadth20.quantile(.8)),("breadth20_low",u.breadth20<=u.breadth20.quantile(.2)),("rotation_high",u.rotation>=u.rotation.quantile(.8)),("rotation_low",u.rotation<=u.rotation.quantile(.2)),
      ("ma_bull_and_amt>=1.2",((u.ma7>u.ma20)&(u.ma20>u.ma56))&(u.amt_ratio>=1.2)),("top20_top20_and_amt>=1.2",(u.top20>=u.top20.quantile(.8))&(u.amt_ratio>=1.2)),
    ]
    for name,mask in variants:
        k=mask.fillna(False);out["D13"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    for tag,lo,hi in [("train_2022_2024","2022","2024"),("review_2025_2026","2025","2026")]:
        g=u[(u.signal.str[:4]>=lo)&(u.signal.str[:4]<=hi)];rec={"base":opt(g)}
        for name,mask in [("above_ma20",g.idx_close>g.ma20),("ma_bull",(g.ma7>g.ma20)&(g.ma20>g.ma56)),("amt_ratio>=1.2",g.amt_ratio>=1.2),("amt_ratio<=0.8",g.amt_ratio<=0.8),("top20_top20",g.top20>=g.top20.quantile(.8)),("disp20_top20",g.disp20>=g.disp20.quantile(.8)),("rotation_high",g.rotation>=g.rotation.quantile(.8))]:
            k=mask.fillna(False);rec[name]={"flagged":opt(g[k]),"not":opt(g[~k])}
        out["splits"][tag]=rec
    for name,cond in [("skip_below_ma20",lambda m:m.idx_close>=m.ma20),("skip_bear",lambda m:m.idx_regime!="bear"),("skip_amt_low",lambda m:m.amt_ratio>=0.8),("skip_amt_high",lambda m:m.amt_ratio<=1.2),("skip_top20_low",lambda m:m.top20>=m.top20.quantile(.2)),("skip_disp_high",lambda m:m.disp20<=m.disp20.quantile(.8)),("skip_rotation_high",lambda m:m.rotation<=m.rotation.quantile(.8))]:
        out["account"][name]=account(c,name,cond)
    # baseline account
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"];w=(1+o.net).cumprod();out["account"]["baseline"]=dict(n=len(o),net_pct=round(float((w.iloc[-1]-1)*100),2),dd_pct=round(float((1-w/w.cummax()).max()*100),2),win_pct=round(float((o.net>0).mean()*100),1))
    # D5 minute feasibility
    mb=R/"data/minute/by_stock"
    files=list(mb.glob("*.parquet")) if mb.exists() else []
    out["D5"]={"status":"deferred","minute_files":len(files),"note":"分时数据按股票parquet存在，但4个假设已用日线/资金/角色数据；D5需逐日逐股分钟读取与板块/大盘相对强度定义，下一轮单独做；本轮未将分钟数据混入D13。"}
    A.mkdir(parents=True,exist_ok=True);(A/"v7_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

def add_features(c,pa):
    f=daily_features(pa);m=c.merge(f,on="signal",how="left");return candidate(m)

if __name__=="__main__":main()
