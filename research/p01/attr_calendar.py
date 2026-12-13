# -*- coding: utf-8 -*-
"""日期效应测试：A股/P01 的星期、节前节后、月末效应（研究记录）。

run: python research/p01/attr_calendar.py
输出: reports/calendar_effects.json
"""
import json,math,pickle
from datetime import datetime,timedelta
from pathlib import Path
import numpy as np
from scipy import stats as sps
ROOT=Path(__file__).resolve().parents[2]
import sys
sys.path.insert(0, str(ROOT))


def main():
    m=pickle.loads((ROOT/"data/backtest/cache/marketx_live.pkl").read_bytes())
    days=sorted(d for d in m if d<="20261204")
    # SSE close
    from engine.v7_index import load_sse
    icl,_amt,_info=load_sse(days)
    icl=np.array(icl,dtype=float)
    idx={d:i for i,d in enumerate(days)}
    def dt(d): return datetime.strptime(d,"%Y%m%d")
    def wk(d): return dt(d).weekday()
    # gaps
    prev_gap={}; next_gap={}
    for i,d in enumerate(days):
        if i>0: prev_gap[d]=(dt(d)-dt(days[i-1])).days
        if i<len(days)-1: next_gap[d]=(dt(days[i+1])-dt(d)).days
    # index returns
    ret=np.full(len(days),np.nan); ret[1:]=np.diff(np.log(icl))*100
    def stats(v):
        v=np.array([x for x in v if np.isfinite(x)]);
        if len(v)<2: return {"n":len(v)}
        return {"n":len(v),"mean":round(float(v.mean()),3),"median":round(float(np.median(v)),3),"win":round(float((v>0).mean()*100),1)}
    def ttest(a,b):
        a=np.array([x for x in a if np.isfinite(x)]); b=np.array([x for x in b if np.isfinite(x)])
        if len(a)<3 or len(b)<3: return None
        return round(float(sps.ttest_ind(a,b,equal_var=False).pvalue),3)
    week_names=["周一","周二","周三","周四","周五"]
    out={"index_weekday":{},"index_calendar":{},"p01":{}}
    for w in range(5):
        vals=[ret[i] for i,d in enumerate(days) if wk(d)==w and i>0]
        base=[ret[i] for i,d in enumerate(days) if wk(d)!=w and i>0]
        out["index_weekday"][week_names[w]]={**stats(vals),"p_vs_rest":ttest(vals,base)}
    # calendar groups
    pre_hol=[d for d in days if next_gap.get(d,0)>3]
    post_hol=[d for d in days if prev_gap.get(d,0)>3]
    pre_week=[d for d in days if wk(d)==4]  # Friday
    mon=[d for d in days if wk(d)==0]
    month_end=[]
    for i,d in enumerate(days):
        if i==len(days)-1 or dt(days[i+1]).month!=dt(d).month: month_end.append(d)
    for name,arr in [("节前最后交易日",pre_hol),("节后首个交易日",post_hol),("周五",pre_week),("周一",mon),("月末最后交易日",month_end)]:
        vals=[ret[idx[d]] for d in arr if idx[d]>0]
        base=[ret[i] for i,d in enumerate(days) if d not in set(arr) and i>0]
        out["index_calendar"][name]={**stats(vals),"p_vs_rest":ttest(vals,base)}
    # P01 trades
    base=json.loads((ROOT/"reports/v7_base_latest.json").read_text(encoding="utf-8"))
    cost=float(base.get("cost_all_in_pct_exact") or 0.36908)/100
    trs=[]
    for t in base["trades"]:
        d=str(t.get("d")); x=str(t.get("x"));
        if d not in idx or x not in idx: continue
        r=((1+float(t.get("ret") or 0)/100)*(1-cost)-1)*100
        trs.append({"d":d,"x":x,"net":r})
    def gstats(rows):
        v=np.array([r["net"] for r in rows]);
        if len(v)==0: return {"n":0}
        return {"n":len(v),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"win":round(float((v>0).mean()*100),1),"comp":round(float(np.prod(1+v/100)-1)*100,1)}
    out["p01"]["baseline"]=gstats(trs)
    # buy weekday / signal weekday / sell weekday
    for label,key in [("买入日星期","d"),("卖出日星期","x")]:
        out["p01"][label]={}
        for w in range(5):
            rows=[r for r in trs if wk(r[key])==w]
            out["p01"][label][week_names[w]]=gstats(rows)
    # signal day = previous trading day before buy d
    out["p01"]["信号日星期"]={}
    for w in range(5):
        rows=[]
        for r in trs:
            i=idx[r["d"]]-1
            if i>=0 and wk(days[i])==w: rows.append(r)
        out["p01"]["信号日星期"][week_names[w]]=gstats(rows)
    # calendar filters
    sets={
     "跳过周四买入":lambda r: wk(r["d"])!=3,
     "只在周一二买入":lambda r: wk(r["d"]) in (0,1),
     "跳过节前买入":lambda r: r["d"] not in set(pre_hol),
     "跳过周五买入":lambda r: wk(r["d"])!=4,
     "跳过月末买入":lambda r: r["d"] not in set(month_end),
    }
    out["p01"]["calendar_filters"]={k:gstats([r for r in trs if fn(r)]) for k,fn in sets.items()}
    # daily nav weekday effect
    nav=json.loads((ROOT/"reports/v7_nav.json").read_text(encoding="utf-8"))
    nret=[]
    for i in range(1,len(nav["days"])):
        d=nav["days"][i]; v=nav["net_nav"][i]/nav["net_nav"][i-1]-1
        nret.append((d,v*100))
    out["p01"]["nav_weekday"]={}
    for w in range(5):
        vals=[v for d,v in nret if wk(d)==w]
        out["p01"]["nav_weekday"][week_names[w]]={**stats(vals)}
    (ROOT/"reports/calendar_effects.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1))


if __name__ == "__main__":
    main()
