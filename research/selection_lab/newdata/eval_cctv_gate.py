#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate CCTV-news policy gate on best deep+LLM config."""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT=Path(r"E:/quant-dragon")
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime"))
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R
import regime_lib as L
import eval_lib as E

OUT=ROOT/"research/selection_lab/newdata/cctv_gate_results.json"

def main():
    panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx()
    preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes())
    variants=R.attach_preds(df,preds); R.add_scores(df,variants)
    cctv=pickle.loads((ROOT/"research/selection_lab/newdata/cctv_daily.pkl").read_bytes())
    # cctv dates are YYYYMMDD
    def cv(day,key,default=0): return (cctv.get(str(day)) or {}).get(key,default)
    df["cctv_score"]=df.day.map(lambda d: cv(d,"score",0.0))
    df["cctv_policy"]=df.day.map(lambda d: cv(d,"policy",0))
    df["cctv_pos"]=df.day.map(lambda d: cv(d,"pos",0))
    df["cctv_strong"]=df.day.map(lambda d: cv(d,"strong",0))
    base=R.L.gate_mask(df,"gate_baseline") & R.L.filter_mask(df,"f_no_zombie") & (df["v3_regbal_zb1"].values>0)
    conds={
        "none":lambda d:np.ones(len(d),bool),
        "cctv_policy>0":lambda d:d.cctv_policy.values>0,
        "cctv_policy>=2":lambda d:d.cctv_policy.values>=2,
        "cctv_policy>=4":lambda d:d.cctv_policy.values>=4,
        "cctv_pos>0":lambda d:d.cctv_pos.values>0,
        "cctv_strong>0":lambda d:d.cctv_strong.values>0,
        "cctv_score>0":lambda d:d.cctv_score.values>0,
        "cctv_score>0.5":lambda d:d.cctv_score.values>0.5,
        "cctv_policy>0&score>0":lambda d:(d.cctv_policy.values>0)&(d.cctv_score.values>0),
    }
    res=[]
    for name,f in conds.items():
        m=base & f(df)
        if m.sum()<10: continue
        r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,name)
        if r: res.append(r)
    res.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
    OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in res],ensure_ascii=False,indent=2))

if __name__=="__main__": main()
