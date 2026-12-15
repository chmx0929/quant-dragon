# -*- coding: utf-8 -*-
"""V5：D10宽基ETF份额代理验证 + D11市场级账户跳过检验。

说明：
- D10 用宽基ETF总份额变化作为“国家队/汇金买卖”的代理，不是实际持仓；
- D11 对96笔实际订单做“市场级跳过”（skip新开仓日、不递补）的账户路径检验；
- 只读研究，不改P01。
"""
from __future__ import annotations
import json,pickle,collections
from pathlib import Path
import numpy as np
import pandas as pd
import validate_v4 as v4

R=v4.R;D=v4.D;A=v4.A
BROAD=["510300.SH","159919.SZ","510350.SH","510390.SH","515380.SH","510050.SH","510850.SH"]

def etf_proxy():
    s=pickle.loads((R/"data/etf/share.pkl").read_bytes())
    frames=[]
    for k in BROAD:
        d=s.get(k)
        if d is None:continue
        x=d[["trade_date","fd_share"]].copy();x["trade_date"]=x["trade_date"].astype(str);x["fd_share"]=pd.to_numeric(x["fd_share"],errors="coerce")
        x=x.groupby("trade_date",as_index=False)["fd_share"].sum();x["fund"]=k;frames.append(x)
    if not frames:return {}
    allx=pd.concat(frames);pivot=allx.pivot_table(index="trade_date",columns="fund",values="fd_share",aggfunc="sum").sort_index()
    # 只在6只核心宽基都已有数据的日期计算，避免新基金成立造成份额跳升
    pivot=pivot.dropna(how="any")
    total=pivot.sum(axis=1)
    out={}
    for i,d in enumerate(total.index):
        def chg(n):
            if i<n:return None
            prev=total.iloc[i-n]
            return float(total.iloc[i]/prev-1)*100 if prev>0 else None
        out[d]=dict(total=float(total.iloc[i]),chg1=chg(1),chg5=chg(5),chg20=chg(20))
    return out

def account_skip(orders,c):
    o=orders.copy();o["signal"]=o.signal.astype(str);o["code"]=o.code.astype(str)
    m=o.merge(c,on=["signal","code"],how="left",suffixes=("","_c"))
    base=(1+m.net).cumprod();base_dd=(1-base/base.cummax()).max()*100
    def run(keep):
        g=m[keep].copy();w=(1+g.net).cumprod();ret=(w.iloc[-1]-1)*100 if len(w) else 0.0;dd=(1-w/w.cummax()).max()*100 if len(w) else 0.0
        return dict(n=len(g),net_pct=round(float(ret),2),dd_pct=round(float(dd),2),win_pct=round(float((g.net>0).mean()*100),1) if len(g) else None,skipped=int((~keep).sum()))
    out={"baseline":dict(n=len(m),net_pct=round(float((base.iloc[-1]-1)*100),2),dd_pct=round(float(base_dd),2),win_pct=round(float((m.net>0).mean()*100),1))}
    tests=[("D11_skip_limit_up_lt80",m.limit_up>=80),("D11_skip_max_board_ge10",m.max_board<10),("D11_skip_broken_ge30",m.broken<30),("D11_skip_broken_rate_ge0.34",m.broken_rate<0.34),("D1_skip_risk_ge2",m.risk_ups<2),("D1_skip_stage_risk",m.stage_risk_ups<1)]
    for k,keep in tests:out[k]=run(keep.fillna(False))
    return out,m

def main():
    pa=v4.price_arrays();c=v4.add_returns(v4.candidate_frame(),pa);c=v4.add_d9(c,pa)
    orders=pd.read_csv(v4.ORDERS);orders=orders[orders.status=="已平仓"] if "status" in orders.columns else orders
    # D10 proxy
    proxy=etf_proxy();px=pd.DataFrame([dict(signal=k,**v) for k,v in proxy.items()])
    c10=c.merge(px,on="signal",how="left");uni=c10[c10.eligible_open & c10.market_pass].copy()
    d10={"source":"宽基ETF份额代理：510300/159919/510350/510390/515380/510050/510850六只核心宽基ETF总份额；不等于汇金持仓","dates":int(len(px)),"last":px.signal.max() if len(px) else None,"coverage":int(uni.chg5.notna().sum()),"base":v4.opt_metrics(uni[uni.chg5.notna()])}
    g=uni[uni.chg5.notna()]
    d10["variants"]={}
    for name,mask in [("chg5<0",g.chg5<0),("chg5_bottom20",g.chg5<=g.chg5.quantile(.2)),("chg20<0",g.chg20<0),("chg20_bottom20",g.chg20<=g.chg20.quantile(.2)),("chg1<0",g.chg1<0)]:
        keep=mask.fillna(False);d10["variants"][name]={"flagged":v4.opt_metrics(g[keep]),"not":v4.opt_metrics(g[~keep])}
    # selected orders D10
    om=orders.copy();om["signal"]=om.signal.astype(str);om["code"]=om.code.astype(str);sett=om.merge(px,on="signal",how="left")
    d10["selected"]={"coverage":int(sett.chg5.notna().sum()),"base":v4.stats(sett.net)}
    for name,mask in [("chg5<0",sett.chg5<0),("chg5_bottom20",sett.chg5<=sett.chg5.quantile(.2)),("chg20<0",sett.chg20<0)]:
        keep=mask.fillna(False);d10["selected"][name]={"flagged":v4.stats(sett.loc[keep,"net"]),"not":v4.stats(sett.loc[~keep,"net"])}
    # D11 account
    acct,m=account_skip(orders,c)
    out={"version":"v5","generated_at":"2026-12-15","D10_proxy":d10,"D11_account":acct,"notes":["D10是宽基ETF份额代理，不是汇金真实持仓或申赎明细；只能作为方向性线索。","D11账户检验为96笔订单按“跳过当日新开仓、不递补”复合；回撤按逐笔净值，不含持仓期间日回撤。","未改P01。"]}
    A.mkdir(parents=True,exist_ok=True);(A/"v5_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

if __name__=="__main__":main()
