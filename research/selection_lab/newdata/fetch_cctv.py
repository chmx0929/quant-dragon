#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch historical CCTV news from Tushare and score daily policy sentiment."""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path
from datetime import date, timedelta
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
import scripts.backtest_plan_portfolio as B
from quant.news.sentiment import score, label_policy_tools
OUT=ROOT/"research/selection_lab/newdata"; OUT.mkdir(parents=True,exist_ok=True)

def main():
    pro=B.TX._pro(); d0=date(2024,1,1); d1=date(2026,11,27); out={}; n=0
    d=d0
    while d<=d1:
        ds=d.strftime("%Y%m%d")
        try:
            df=pro.cctv_news(date=ds)
            if df is not None and len(df):
                pos=neg=strong=pol=0; tot=0.0
                for _,r in df.iterrows():
                    txt=str(r.get("title") or "")+" "+str(r.get("content") or "")[:500]
                    sc,dr=score(txt); tot+=float(sc)
                    if sc>0: pos+=1
                    if sc<0: neg+=1
                    if sc>=3: strong+=1
                    pol+=len(label_policy_tools(txt))
                out[ds]={"n":len(df),"score":round(tot/len(df),3),"pos":pos,"neg":neg,"strong":strong,"policy":pol}
        except Exception as e:
            out[ds]={"error":type(e).__name__,"msg":str(e)[:80]}
        n+=1
        if n%100==0: print("[cctv]",n,ds,"rows",len(out),flush=True)
        d+=timedelta(days=1)
    (OUT/"cctv_daily.pkl").write_bytes(pickle.dumps(out,protocol=4))
    print("saved",len(out),"days",OUT/"cctv_daily.pkl")

if __name__=="__main__": main()
