# -*- coding: utf-8 -*-
"""V8：D5 分时抗跌/主动修复研究（信号日分时 + 次日开盘30分钟确认）。

只读研究；不改P01。分钟数据来自 data/minute/by_stock/*.parquet。
"""
from __future__ import annotations
import json,pickle
from pathlib import Path
import numpy as np
import pandas as pd
import validate_v4 as v4

R=v4.R;D=v4.D;A=v4.A
MIN=R/"data/minute/by_stock"

def minute_features(need):
    # need: dict code -> set(dates)
    out={}
    for code,dates in need.items():
        fp=MIN/(code.replace(".","_")+".parquet")
        if not fp.exists():continue
        d=pd.read_parquet(fp,columns=["trade_time","open","close","high","low","vol","amount"])
        d["date"]=d["trade_time"].astype(str).str[:10].str.replace("-","")
        d["hm"]=d["trade_time"].astype(str).str[11:16]
        d=d[d.date.isin(dates)]
        for day,g in d.groupby("date"):
            if len(g)<20:continue
            g=g.sort_values("hm")
            o=float(g["open"].iloc[0]);c=float(g["close"].iloc[-1]);hi=float(g["high"].max());lo=float(g["low"].min())
            vwap=float(g["amount"].sum()/g["vol"].sum()) if g["vol"].sum()>0 else float("nan")
            morning=g[g.hm<="11:30"];tail=g[g.hm<="14:30"];first=g[g.hm<="10:00"]
            mclose=float(morning["close"].iloc[-1]) if len(morning) else float("nan")
            tclose=float(tail["close"].iloc[-1]) if len(tail) else float("nan")
            fclose=float(first["close"].iloc[-1]) if len(first) else float("nan")
            floc=float((fclose-first["low"].min())/(first["high"].max()-first["low"].min())) if len(first) and first["high"].max()>first["low"].min() else float("nan")
            out.setdefault((code,day),{}).update(dict(
                d5_open=o,d5_close=c,d5_high=hi,d5_low=lo,d5_vwap=vwap,
                d5_day_ret=(c/o-1) if o else float("nan"),
                d5_low_rec=(c/lo-1) if lo else float("nan"),
                d5_vwap_prem=(c/vwap-1) if np.isfinite(vwap) and vwap else float("nan"),
                d5_close_loc=((c-lo)/(hi-lo)) if hi>lo else float("nan"),
                d5_afternoon=(c/mclose-1) if np.isfinite(mclose) and mclose else float("nan"),
                d5_tail30=(c/tclose-1) if np.isfinite(tclose) and tclose else float("nan"),
                d5_downside=(lo/o-1) if o else float("nan"),
                d5_first30_ret=(fclose/o-1) if np.isfinite(fclose) and o else float("nan"),
                d5_first30_loc=floc,d5_first30_close=fclose,
            ))
    return out

def opt(g):return v4.opt_metrics(g) if len(g) else {"n":0,"net1":None,"net3":None}

def main():
    pa=v4.price_arrays();c=v4.add_returns(v4.candidate_frame(),pa);c=c.reset_index(drop=True)
    # need minute dates: signal and next_day
    need={}
    for r in c.itertuples(index=False):
        need.setdefault(r.code,set()).update([r.signal,r.next_day])
    feats=minute_features(need)
    rows=[]
    for r in c.itertuples(index=False):
        s=feats.get((r.code,r.signal),{});n=feats.get((r.code,r.next_day),{})
        rows.append(dict(**{k:v for k,v in s.items()},**{("n_"+k):v for k,v in n.items()}))
    cc=pd.concat([c.reset_index(drop=True),pd.DataFrame(rows)],axis=1)
    pos=pa["pos"];col=pa["col"];days=pa["days"];ret10=[];ret3_10=[]
    for r in cc.itertuples(index=False):
        j=col.get(r.code);t1=pos.get(r.next_day);e=getattr(r,"n_d5_first30_close",None)
        if j is None or t1 is None or not np.isfinite(e) or e<=0:ret10.append(None);ret3_10.append(None);continue
        cl=pa["close"][t1,j]*pa["factor"][t1,j];t3=min(t1+2,len(days)-1);c3=pa["close"][t3,j]*pa["factor"][t3,j]
        e_adj=e*pa["factor"][t1,j]
        ret10.append(cl/e_adj-1 if np.isfinite(cl) and np.isfinite(e_adj) and e_adj>0 else None);ret3_10.append(c3/e_adj-1 if np.isfinite(c3) and np.isfinite(e_adj) and e_adj>0 else None)
    cc["ret10"]=ret10;cc["ret3_10"]=ret3_10
    u=cc[cc.eligible_open & cc.market_pass].copy()
    cov=u.d5_close_loc.notna().sum() if "d5_close_loc" in u else 0
    out={"coverage_signal":int(cov),"base":opt(u),"variants":{},"splits":{},"selected":{},"first30":{},"buyday":{}}
    variants=[
      ("close_loc>=0.6",u.d5_close_loc>=0.6),("close_loc>=0.75",u.d5_close_loc>=0.75),("close_loc<0.4",u.d5_close_loc<0.4),
      ("low_rec>=1.03",u.d5_low_rec>=1.03),("low_rec>=1.05",u.d5_low_rec>=1.05),
      ("vwap_prem>=0",u.d5_vwap_prem>=0),("vwap_prem>=0.01",u.d5_vwap_prem>=0.01),("vwap_prem<0",u.d5_vwap_prem<0),
      ("afternoon>=0",u.d5_afternoon>=0),("afternoon>=0.01",u.d5_afternoon>=0.01),("afternoon<0",u.d5_afternoon<0),
      ("tail30>=0",u.d5_tail30>=0),("tail30>=0.01",u.d5_tail30>=0.01),
      ("downside>=-0.02",u.d5_downside>=-0.02),("downside<=-0.05",u.d5_downside<=-0.05),
      ("strong_close_vwap",(u.d5_close_loc>=0.6)&(u.d5_vwap_prem>=0)),
      ("weak_close_or_vwap",(u.d5_close_loc<0.4)|(u.d5_vwap_prem<0)),
    ]
    for name,mask in variants:
        k=mask.fillna(False);out["variants"][name]={"flagged":opt(u[k]),"not":opt(u[~k])}
    for tag,lo,hi in [("train_2022_2024","2022","2024"),("review_2025_2026","2025","2026")]:
        g=u[(u.signal.str[:4]>=lo)&(u.signal.str[:4]<=hi)];rec={"base":opt(g)}
        for name,mask in [("close_loc>=0.6",g.d5_close_loc>=0.6),("low_rec>=1.03",g.d5_low_rec>=1.03),("vwap_prem>=0",g.d5_vwap_prem>=0),("afternoon>=0",g.d5_afternoon>=0),("strong_close_vwap",(g.d5_close_loc>=0.6)&(g.d5_vwap_prem>=0)),("weak_close_or_vwap",(g.d5_close_loc<0.4)|(g.d5_vwap_prem<0))]:
            k=mask.fillna(False);rec[name]={"flagged":opt(g[k]),"not":opt(g[~k])}
        out["splits"][tag]=rec
    # selected 96
    o=pd.read_csv(v4.ORDERS);o=o[o.status=="已平仓"].copy();o["signal"]=o.signal.astype(str);o["code"]=o.code.astype(str);m=o.merge(cc,on=["signal","code"],how="left",suffixes=("","_c"))
    out["selected"]={"n":int(len(m)),"coverage":int(m.d5_close_loc.notna().sum()),"base":v4.stats(m.net)}
    for name,mask in [("close_loc>=0.6",m.d5_close_loc>=0.6),("low_rec>=1.03",m.d5_low_rec>=1.03),("vwap_prem>=0",m.d5_vwap_prem>=0),("afternoon>=0",m.d5_afternoon>=0),("strong_close_vwap",(m.d5_close_loc>=0.6)&(m.d5_vwap_prem>=0)),("weak_close_or_vwap",(m.d5_close_loc<0.4)|(m.d5_vwap_prem<0))]:
        k=mask.fillna(False);out["selected"][name]={"flagged":v4.stats(m.loc[k,"net"]),"not":v4.stats(m.loc[~k,"net"])}
    # buy-day first30 (not known at open; research only)
    g=u[u.n_d5_first30_ret.notna() & u.ret10.notna()].copy();out["first30"]={"coverage":int(len(g)),"note":"买入推迟到10:00，按10:00收盘价入场，至当日收盘/3日；不是P01开盘买入","base":{"ret10":v4.stats(g.ret10),"ret3_10":v4.stats(g.ret3_10)}}
    for name,mask in [("first30_ret>=0",g.n_d5_first30_ret>=0),("first30_ret>=0.01",g.n_d5_first30_ret>=0.01),("first30_ret<0",g.n_d5_first30_ret<0),("first30_loc>=0.6",g.n_d5_first30_loc>=0.6)]:
        k=mask.fillna(False);out["first30"][name]={"flagged":{"ret10":v4.stats(g.loc[k,"ret10"]),"ret3_10":v4.stats(g.loc[k,"ret3_10"])},"not":{"ret10":v4.stats(g.loc[~k,"ret10"]),"ret3_10":v4.stats(g.loc[~k,"ret3_10"])}}
    A.mkdir(parents=True,exist_ok=True);(A/"v8_validation.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=1)[:12000])

if __name__=="__main__":main()
