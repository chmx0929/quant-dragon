# -*- coding: utf-8 -*-
"""9:50 条件执行回测：低开->9:50买、高开->9:50卖，是否优于P01开盘执行。只读研究，不改P01。"""
from __future__ import annotations
import sys,json
from pathlib import Path
import numpy as np,pandas as pd
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/"distillation/scripts"));import validate_v4 as v4
A=R/"artifacts/execution_950";A.mkdir(parents=True,exist_ok=True)
PA=v4.price_arrays();COST=0.0036908
cache={}
def load(code):
    if code in cache:return cache[code]
    fp=R/"data/minute/by_stock"/(code.replace(".","_")+".parquet")
    if not fp.exists():cache[code]=None;return None
    d=pd.read_parquet(fp,columns=["trade_time","close"]);d["date"]=d["trade_time"].astype(str).str[:10].str.replace("-","");d["hm"]=d["trade_time"].astype(str).str[11:16];cache[code]=d;return d
def at950(code,day):
    d=load(code)
    if d is None:return np.nan
    g=d[(d.date==day)&(d.hm<="09:50")].sort_values("hm")
    return float(g["close"].iloc[-1]) if len(g) else np.nan
def comp(nets):
    w=(1+pd.Series(nets)).cumprod();return dict(n=int(len(nets)),comp=round(float((w.iloc[-1]-1)*100),2),dd=round(float((1-w/w.cummax()).max()*100),2),win=round(float((pd.Series(nets)>0).mean()*100),1),mean=round(float(pd.Series(nets).mean()*100),2))
def p01():
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"].copy();o["code"]=o.code.astype(str);o["entry"]=o.entry.astype(int).astype(str);o["exit"]=o.exit.astype(int).astype(str)
    rows=[]
    for r in o.itertuples(index=False):
        j=PA["col"][r.code];te=PA["pos"][r.entry];tx=PA["pos"][r.exit]
        oe=float(PA["open"][te,j]);pe=float(PA["pre_close"][te,j]);ox=float(PA["open"][tx,j]);px=float(PA["pre_close"][tx,j]);cx=float(PA["close"][tx,j])
        qe=at950(r.code,r.entry);qx=at950(r.code,r.exit)
        seq=[PA["days"][k] for k in range(te+1,tx+1)];high_days=[]
        for d in seq:
            t=PA["pos"][d];op=float(PA["open"][t,j]);pc=float(PA["pre_close"][t,j])
            if op>pc:high_days.append(d)
        early=None
        for d in high_days:
            q=at950(r.code,d)
            if np.isfinite(q):early=(d,q);break
        rows.append(dict(code=r.code,entry=r.entry,exit=r.exit,signal=str(r.signal),net=r.net,oe=oe,pe=pe,ox=ox,px=px,qe=qe,qx=qx,cx=cx,low_e=oe<pe,high_e=oe>pe,low_x=ox<px,high_x=ox>px,ex_early=early[1] if early else ox,early_date=early[0] if early else "",n_high=len(high_days),cost=(r.exit_raw/r.entry_raw-1)-r.net))
    x=pd.DataFrame(rows)
    out={"n":len(x),"coverage_entry":int(x.qe.notna().sum()),"coverage_exit":int(x.qx.notna().sum()),"counts":{"low_entry":int(x.low_e.sum()),"high_entry":int(x.high_e.sum()),"flat_entry":int((x.oe==x.pe).sum()),"low_exit":int(x.low_x.sum()),"high_exit":int(x.high_x.sum()),"flat_exit":int((x.ox==x.px).sum()),"high_holding_trades":int((x.n_high>0).sum())},"baseline":comp(x.net),"price_effects":{"entry_950_vs_open_all":round(float(((x.qe/x.oe-1)*100).mean()),2),"entry_950_vs_open_low":round(float(((x.loc[x.low_e,"qe"]/x.loc[x.low_e,"oe"]-1)*100).mean()),2),"entry_950_vs_open_high":round(float(((x.loc[x.high_e,"qe"]/x.loc[x.high_e,"oe"]-1)*100).mean()),2),"exit_950_vs_open_all":round(float(((x.qx/x.ox-1)*100).mean()),2),"exit_950_vs_open_high":round(float(((x.loc[x.high_x,"qx"]/x.loc[x.high_x,"ox"]-1)*100).mean()),2),"cost_median":round(float(x.cost.median()*100),3)},"variants":{},"candidate":None}
    def add(name,ent,ex,skip=None):
        net=(ex/ent-1)-x.cost
        if skip is not None:net=net[~skip]
        out["variants"][name]=comp(net)
    add("all_950_entry_exit",x.qe,x.qx)
    add("entry_low_950",np.where(x.low_e,x.qe,x.oe),x.ox)
    add("entry_high_950",np.where(x.high_e,x.qe,x.oe),x.ox)
    add("entry_all_950",x.qe,x.ox)
    add("exit_high_950",x.oe,np.where(x.high_x,x.qx,x.ox))
    add("exit_low_950",x.oe,np.where(x.low_x,x.qx,x.ox))
    add("exit_all_950",x.oe,x.qx)
    add("combo_lowEntry_highExit",np.where(x.low_e,x.qe,x.oe),np.where(x.high_x,x.qx,x.ox))
    add("skip_high_entry",x.oe,x.ox,skip=x.high_e)
    add("skip_high_entry_low950",np.where(x.low_e,x.qe,x.oe),x.ox,skip=x.high_e)
    add("early_high_open_exit_any_day",x.oe,x.ex_early)
    return out
def candidates():
    c=v4.add_returns(v4.candidate_frame(),PA);u=c[c.eligible_open & c.market_pass].copy().reset_index(drop=True)
    rows=[]
    for r in u.itertuples(index=False):
        j=PA["col"][r.code];t=PA["pos"][r.next_day];t3=min(t+2,len(PA["days"])-1)
        o=float(PA["open"][t,j]);pc=float(PA["pre_close"][t,j]);cl=float(PA["close"][t,j]);c3=float(PA["close"][t3,j]);q=at950(r.code,r.next_day)
        rows.append(dict(signal=str(r.signal),code=r.code,next_day=r.next_day,o=o,pc=pc,cl=cl,c3=c3,q=q,low=o<pc,high=o>pc)); 
    x=pd.DataFrame(rows);x["q"]=x.q.fillna(x.o)
    def m(sub,ent,ex):
        r=ex/ent-1-COST;return dict(n=len(sub),mean=round(float(r.mean()*100),2),win=round(float((r>0).mean()*100),1))
    out={"n":len(x),"coverage950":int(x.q.notna().sum()),"low":int(x.low.sum()),"high":int(x.high.sum()),"flat":int((x.o==x.pc).sum()),"all":{"base1":m(x,x.o,x.cl),"base3":m(x,x.o,x.c3),"q1":m(x,x.q,x.cl),"q3":m(x,x.q,x.c3)},"low_open":{"base1":m(x[x.low],x[x.low].o,x[x.low].cl),"q1":m(x[x.low],x[x.low].q,x[x.low].cl),"base3":m(x[x.low],x[x.low].o,x[x.low].c3),"q3":m(x[x.low],x[x.low].q,x[x.low].c3)},"high_open":{"base1":m(x[x.high],x[x.high].o,x[x.high].cl),"q1":m(x[x.high],x[x.high].q,x[x.high].cl),"base3":m(x[x.high],x[x.high].o,x[x.high].c3),"q3":m(x[x.high],x[x.high].q,x[x.high].c3)},"skip_high_base1":m(x[~x.high],x[~x.high].o,x[~x.high].cl),"low950_else_open":m(x,np.where(x.low,x.q,x.o),x.cl),"low950_else_open_train":m(x[x.signal.str[:4]<="2024"],np.where(x[x.signal.str[:4]<="2024"].low,x[x.signal.str[:4]<="2024"].q,x[x.signal.str[:4]<="2024"].o),x[x.signal.str[:4]<="2024"].cl),"low950_else_open_review":m(x[x.signal.str[:4]>="2025"],np.where(x[x.signal.str[:4]>="2025"].low,x[x.signal.str[:4]>="2025"].q,x[x.signal.str[:4]>="2025"].o),x[x.signal.str[:4]>="2025"].cl)}
    return out
def main():
    out={"p01":p01(),"candidates":candidates(),"notes":["P01基线为信号日收盘->次日开盘买、卖出信号日收盘->次日开盘卖；96笔已平仓、2笔未成交不计。","低开/高开=开盘价相对前收；9:50为分钟数据09:50收盘价。","仅替换成交价，未做完整资金/递补重放；early/skip不递补。","候选池495为可成交且过市场门的peer候选；非生产推荐。"]}
    (A/"execution_950.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8");print(json.dumps(out,ensure_ascii=False,indent=1))
if __name__=="__main__":main()
