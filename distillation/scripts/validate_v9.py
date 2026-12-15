# -*- coding: utf-8 -*-
"""V9：D12 竞价/主力图形代理 + D2 国家队/韭菜情绪代理。只读研究，不改P01。"""
from __future__ import annotations
import json,pickle
from pathlib import Path
import numpy as np
import pandas as pd
import validate_v4 as v4

R=v4.R;D=v4.D;A=v4.A

def opt(g):return v4.opt_metrics(g) if len(g) else {"n":0,"net1":None,"net3":None}

def load_auction():
    return pickle.loads((R/"data/auction/auction_o.pkl").read_bytes())

def add_auction(c,pa,A):
    pos=pa["pos"];col=pa["col"];amt=pa["amount"]
    def feat(code,day):
        a=(A.get(day) or {}).get(code)
        if not a:return {}
        j=col.get(code);t=pos.get(day)
        if j is None or t is None:return {}
        pre=float(pa["pre_close"][t,j]);c0=float(a.get("c") or 0);h=float(a.get("h") or 0);l=float(a.get("l") or 0);vw=float(a.get("vwap") or 0);aa=float(a.get("amt") or 0)
        base=amt[t-5:t,j];base=base[np.isfinite(base)&(base>0)];mr=float(base.mean()) if len(base) else float("nan")
        return dict(gap=(c0/pre-1) if pre>0 and c0>0 else None, amt_ratio=(aa/mr) if np.isfinite(mr) and mr>0 else None, vwap_prem=(c0/vw-1) if vw>0 and c0>0 else None, range_pct=((h-l)/pre) if pre>0 and h>=l else None, auc_amt=aa)
    rows=[]
    for r in c.itertuples(index=False):
        a1=feat(r.code,r.signal);a2=feat(r.code,r.next_day)
        rows.append(dict(**{("auc1_"+k):v for k,v in a1.items()},**{("auc2_"+k):v for k,v in a2.items()}))
    return pd.concat([c.reset_index(drop=True),pd.DataFrame(rows)],axis=1)

def etf_proxy():
    s=pickle.loads((R/"data/etf/share.pkl").read_bytes());keys=["510300.SH","159919.SZ","510350.SH","510390.SH","515380.SH","510050.SH","510850.SH"]
    frames=[]
    for k in keys:
        d=s.get(k)
        if d is None:continue
        x=d[["trade_date","fd_share"]].copy();x["trade_date"]=x["trade_date"].astype(str);x["fd_share"]=pd.to_numeric(x["fd_share"],errors="coerce");x=x.groupby("trade_date",as_index=False)["fd_share"].sum();x["fund"]=k;frames.append(x)
    p=pd.concat(frames).pivot_table(index="trade_date",columns="fund",values="fd_share",aggfunc="sum").sort_index().dropna(how="any");tot=p.sum(axis=1)
    out={}
    for i,d in enumerate(tot.index):
        def chg(n):
            if i<n:return None
            return float(tot.iloc[i]/tot.iloc[i-n]-1)*100 if tot.iloc[i-n]>0 else None
        out[d]=dict(nat_chg5=chg(5),nat_chg20=chg(20))
    return out

def d2_features(pa):
    days=pa["days"];pos=pa["pos"];amount=pa["amount"];valid=pa["valid"]
    # 全市场成交额
    tot=np.full(len(days),np.nan)
    for t in range(len(days)):
        ok=valid[t]&np.isfinite(amount[t])&(amount[t]>0)
        if ok.any():tot[t]=float(np.nansum(amount[t][ok]))
    # 两融余额
    mg=pickle.loads((R/"data/alt/margin_20220104-20261208.pkl").read_bytes());mbal={}
    for dt,mp in mg.items():
        s=0.0
        for c,v in mp.items():
            try:s+=float((v or {}).get("rzye") or 0)
            except Exception:pass
        mbal[dt]=s
    # 散户资金残差：moneyflow net - elg - lg
    mf=pickle.loads((R/"data/alt/moneyflow.pkl").read_bytes());retail={}
    for dt,mp in mf.items():
        s=0.0
        for c,v in mp.items():
            try:s+=float(v.get("net") or 0)-float(v.get("elg") or 0)-float(v.get("lg") or 0)
            except Exception:pass
        retail[dt]=s
    rows={}
    for t,d in enumerate(days):
        mb=[mbal.get(days[k]) for k in range(max(0,t-5),t+1) if mbal.get(days[k]) is not None]
        m20=[mbal.get(days[k]) for k in range(max(0,t-20),t+1) if mbal.get(days[k]) is not None]
        rf=[retail.get(days[k]) for k in range(max(0,t-5),t+1) if retail.get(days[k]) is not None]
        ta=[tot[k] for k in range(max(0,t-5),t+1) if np.isfinite(tot[k])]
        mchg5=(mb[-1]/mb[0]-1)*100 if len(mb)>=5 and mb[0]>0 else None
        mchg20=(m20[-1]/m20[0]-1)*100 if len(m20)>=15 and m20[0]>0 else None
        r5=sum(rf)/sum(ta) if rf and ta and sum(ta)>0 else None
        rows[d]=dict(margin_chg5=mchg5,margin_chg20=mchg20,retail_flow5=r5)
    return pd.DataFrame([dict(signal=k,**v) for k,v in rows.items()])

def add_d2(c):
    etf=pd.DataFrame([dict(signal=k,**v) for k,v in etf_proxy().items()]);mf=pd.DataFrame([dict(signal=k,**v) for k,v in {**{}}.items()])
    d2=d2_features(v4.price_arrays())
    return c.merge(etf,on="signal",how="left").merge(d2,on="signal",how="left")

def account(c,cond):
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"].copy();o["signal"]=o.signal.astype(str);o["code"]=o.code.astype(str);m=o.merge(c,on=["signal","code"],how="left",suffixes=("","_c"))
    keep=cond(m).fillna(False);g=m[keep];w=(1+g.net).cumprod();return dict(n=len(g),net_pct=round(float((w.iloc[-1]-1)*100),2) if len(w) else 0,dd_pct=round(float((1-w/w.cummax()).max()*100),2) if len(w) else 0,win_pct=round(float((g.net>0).mean()*100),1) if len(g) else None,skipped=int((~keep).sum()))

def main():
    pa=v4.price_arrays();c=v4.add_returns(v4.candidate_frame(),pa);c=c.reset_index(drop=True)
    AUC=load_auction();c=add_auction(c,pa,AUC);c=add_d2(c)
    u=c[c.eligible_open & c.market_pass].copy()
    out={"coverage":int(len(u)),"base":opt(u),"D12":{},"D12_account":{},"D2":{},"D2_account":{},"splits":{}}
    # D12 signal-day auction
    for name,mask in [("auc1_gap>=0",u.auc1_gap>=0),("auc1_gap>=0.02",u.auc1_gap>=0.02),("auc1_gap<0",u.auc1_gap<0),("auc1_amt_ratio_top20",u.auc1_amt_ratio>=u.auc1_amt_ratio.quantile(.8)),("auc1_amt_ratio_bottom20",u.auc1_amt_ratio<=u.auc1_amt_ratio.quantile(.2)),("auc1_vwap_prem>=0",u.auc1_vwap_prem>=0),("auc1_range_top20",u.auc1_range_pct>=u.auc1_range_pct.quantile(.8))]:
        k=mask.fillna(False);out["D12"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    # D12 buy-day auction (known pre-open)
    for name,mask in [("auc2_gap>=0",u.auc2_gap>=0),("auc2_gap<0",u.auc2_gap<0),("auc2_gap>=0.02",u.auc2_gap>=0.02),("auc2_amt_ratio_top20",u.auc2_amt_ratio>=u.auc2_amt_ratio.quantile(.8)),("auc2_amt_ratio_bottom20",u.auc2_amt_ratio<=u.auc2_amt_ratio.quantile(.2)),("auc2_vwap_prem>=0",u.auc2_vwap_prem>=0),("auc2_range_top20",u.auc2_range_pct>=u.auc2_range_pct.quantile(.8))]:
        k=mask.fillna(False);out["D12"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    for name,cond in [("skip_auc2_gap<0",lambda m:m.auc2_gap>=0),("skip_auc2_amt_bottom20",lambda m:m.auc2_amt_ratio>=m.auc2_amt_ratio.quantile(.2)),("skip_auc2_vwap<0",lambda m:m.auc2_vwap_prem>=0)]:
        out["D12_account"][name]=account(c,cond)
    # D2
    for name,mask in [("nat_chg5>0",u.nat_chg5>0),("nat_chg5<0",u.nat_chg5<0),("nat_chg20>0",u.nat_chg20>0),("nat_chg20<0",u.nat_chg20<0),("margin_chg5_top20",u.margin_chg5>=u.margin_chg5.quantile(.8)),("margin_chg5_bottom20",u.margin_chg5<=u.margin_chg5.quantile(.2)),("retail_flow5_top20",u.retail_flow5>=u.retail_flow5.quantile(.8)),("retail_flow5_bottom20",u.retail_flow5<=u.retail_flow5.quantile(.2)),("nat_buy_retail_hot",(u.nat_chg5>0)&(u.retail_flow5>=u.retail_flow5.quantile(.8))),("nat_sell_retail_cold",(u.nat_chg5<0)&(u.retail_flow5<=u.retail_flow5.quantile(.2)))]:
        k=mask.fillna(False);out["D2"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    for name,cond in [("skip_nat_chg5<0",lambda m:m.nat_chg5>=0),("skip_nat_chg5>0",lambda m:m.nat_chg5<=0),("skip_margin_top20",lambda m:m.margin_chg5<=m.margin_chg5.quantile(.8)),("skip_retail_top20",lambda m:m.retail_flow5<=m.retail_flow5.quantile(.8)),("skip_retail_bottom20",lambda m:m.retail_flow5>=m.retail_flow5.quantile(.2))]:
        out["D2_account"][name]=account(c,cond)
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"];w=(1+o.net).cumprod();base=dict(n=len(o),net_pct=round(float((w.iloc[-1]-1)*100),2),dd_pct=round(float((1-w/w.cummax()).max()*100),2),win_pct=round(float((o.net>0).mean()*100),1));out["account_baseline"]=base
    A.mkdir(parents=True,exist_ok=True);(A/"v9_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

if __name__=="__main__":main()
