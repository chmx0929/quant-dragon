# -*- coding: utf-8 -*-
"""0AMV（活跃市值/活筹指数）代理：对 P01 156 笔入场做归因，判断是否有增量。

公式来源：指南针 0AMV 民间复刻（逐股活筹池 f_t=q_t+(12/13)(1-q_t)f_{t-1}，
V=close×float_shares×f，ΣV）。本机用 cache 的 turnover_rate/circ_mv 代理，
不是官方读数，结论只作先行归因。

run: python research/p01/attr_amv.py
output: reports/amv_attribution.json
"""
import json, pickle, math
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2]


def main():
    m=pickle.loads((ROOT/"data/backtest/cache/marketx_live.pkl").read_bytes())
    days=sorted(d for d in m if d<="20261204")
    codes=sorted({c for d in days for c in m[d]})
    ci={c:i for i,c in enumerate(codes)}
    n=len(codes)
    f=np.zeros(n); last_v=np.zeros(n)
    amv=np.full(len(days),np.nan)
    for t,d in enumerate(days):
        day=m[d]
        for c,q in day.items():
            j=ci.get(c)
            if j is None: continue
            tr=q.get("turnover_rate"); cmv=q.get("circ_mv")
            if tr is None or cmv is None: continue
            try:
                tr=float(tr); cmv=float(cmv)
            except (TypeError,ValueError): continue
            if not (math.isfinite(tr) and math.isfinite(cmv)) or cmv<=0: continue
            qq=min(1.0,max(0.0,tr/100.0))
            f[j]=qq+(12.0/13.0)*(1.0-qq)*f[j]
            last_v[j]=cmv*1e4*f[j]
        amv[t]=float(np.nansum(last_v))
    amv=np.array(amv)
    chg=np.full(len(days),np.nan); chg[1:]=np.diff(np.log(amv))*100
    ma={p:np.full(len(days),np.nan) for p in (10,20,60)}
    for p in ma:
        for i in range(p,len(days)): ma[p][i]=np.nanmean(amv[i-p:i])
    c5=np.full(len(days),np.nan)
    for i in range(5,len(days)): c5[i]=(amv[i]/amv[i-5]-1)*100
    base=json.loads((ROOT/"reports/v7_base_latest.json").read_text(encoding="utf-8"))
    cost=float(base.get("cost_all_in_pct_exact") or base.get("cost_all_in_pct") or 0.36908)/100.0
    trs=base["trades"]
    didx={d:i for i,d in enumerate(days)}
    rows=[]
    for tr in trs:
        x=didx.get(str(tr.get("d") or ""))  # d = buy day; signal day = previous
        if x is None or x<1: continue
        i=x-1
        ret=float(tr.get("ret") or 0.0)
        net=((1+ret/100)*(1-cost)-1)*100
        rows.append(dict(d=days[i], code=tr.get("c"), net=net, ret=ret,
                         amv_chg=chg[i], amv_gt_ma10=(amv[i]>ma[10][i]) if np.isfinite(ma[10][i]) else None,
                         amv_gt_ma20=(amv[i]>ma[20][i]) if np.isfinite(ma[20][i]) else None,
                         amv_gt_ma60=(amv[i]>ma[60][i]) if np.isfinite(ma[60][i]) else None,
                         amv_c5=c5[i]))
    # sentiment + limit counts
    sent=pickle.loads((ROOT/"data/sentiment/series.pkl").read_bytes()) if (ROOT/"data/sentiment/series.pkl").exists() else {}
    lud=pickle.loads((ROOT/"data/limit/limit_list.pkl").read_bytes()) if (ROOT/"data/limit/limit_list.pkl").exists() else {}
    for r in rows:
        r["sent"]=sent.get(r["d"]); r["limit_up"]=len(lud.get(r["d"],[]) or [])
    def split(rows,key,fn=None):
        a=[]; b=[]
        for r in rows:
            sel = bool(fn(r)) if fn else bool(r.get(key))
            (a if sel else b).append(r["net"])
        def st(v):
            if not v: return {"n":0}
            v=np.array(v); return {"n":len(v),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"win":round(float((v>0).mean()*100),1)}
        sa, sb = st(a), st(b)
        try:
            from scipy import stats
            if len(a)>2 and len(b)>2:
                sa["p_vs_other"]=round(float(stats.ttest_ind(a,b,equal_var=False).pvalue),3)
        except Exception:
            pass
        return sa,sb
    def auc(vals,labels):
        pairs=[(v,1 if y>0 else 0) for v,y in zip(vals,labels) if v is not None and np.isfinite(v)]
        if not pairs: return None
        pos=[v for v,y in pairs if y]; neg=[v for v,y in pairs if not y]
        if not pos or not neg: return None
        wins=sum(1 for p in pos for q in neg if p>q)+0.5*sum(1 for p in pos for q in neg if p==q)
        return round(wins/(len(pos)*len(neg)),3)
    out={"n":len(rows),"baseline":{"mean":round(float(np.mean([r["net"] for r in rows])),2),
         "median":round(float(np.median([r["net"] for r in rows])),2),
         "win":round(float(np.mean([r["net"]>0 for r in rows])*100),1)},"splits":{},"auc":{}}
    for key in ("amv_gt_ma10","amv_gt_ma20","amv_gt_ma60"):
        good,bad=split(rows,key)
        out["splits"][key]={"true":good,"false":bad}
    for key in ("amv_chg","amv_c5"):
        good,bad=split(rows,None,lambda r,k=key: (r[k] is not None and np.isfinite(r[k]) and r[k]>0))
        out["splits"][key+"_>0"]={"true":good,"false":bad}
        out["auc"][key]=auc([r[key] for r in rows],[r["net"] for r in rows])
    # correlation with existing gates
    import statistics
    for k in ("amv_chg","amv_c5"):
        pairs=[(r[k],r["sent"]) for r in rows if r[k] is not None and r["sent"] is not None]
        if len(pairs)>3:
            xs=np.array([p[0] for p in pairs]); ys=np.array([p[1] for p in pairs])
            out.setdefault("corr_sent",{})[k]=round(float(np.corrcoef(xs,ys)[0,1]),3)
        pairs=[(r[k],r["limit_up"]) for r in rows if r[k] is not None]
        if len(pairs)>3:
            xs=np.array([p[0] for p in pairs]); ys=np.array([p[1] for p in pairs])
            out.setdefault("corr_limit",{})[k]=round(float(np.corrcoef(xs,ys)[0,1]),3)
    out["amv"]={"start":days[0],"end":days[-1],"last":round(float(amv[-1]),2),"chg_last":round(float(chg[-1]),3)}
    (ROOT/"reports/amv_attribution.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1))


if __name__ == "__main__":
    main()
