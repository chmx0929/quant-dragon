#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Grid: deep+LLM gates/filters + CCTV policy gate; target n>=80 >61.3."""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT=Path(r"E:/quant-dragon")
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime"))
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R
import regime_lib as L
import regime_rules as RR
import eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/cctv_grid_results.json"

def main():
    panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx()
    preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes())
    variants=R.attach_preds(df,preds); R.add_scores(df,variants)
    cctv=pickle.loads((ROOT/"research/selection_lab/newdata/cctv_daily.pkl").read_bytes())
    def cv(day,key,default=0): return (cctv.get(str(day)) or {}).get(key,default)
    df["cctv_score"]=df.day.map(lambda d: cv(d,"score",0.0)); df["cctv_policy"]=df.day.map(lambda d: cv(d,"policy",0)); df["cctv_pos"]=df.day.map(lambda d: cv(d,"pos",0)); df["cctv_strong"]=df.day.map(lambda d: cv(d,"strong",0))
    RR._ensure(df)
    cvconds={
        "none":lambda d:np.ones(len(d),bool),
        "cp>0":lambda d:d.cctv_policy.values>0,
        "cp>=2":lambda d:d.cctv_policy.values>=2,
        "cp>=4":lambda d:d.cctv_policy.values>=4,
        "cs>0":lambda d:d.cctv_strong.values>0,
        "cscore>0.5":lambda d:d.cctv_score.values>0.5,
        "cp>0|cs>0":lambda d:(d.cctv_policy.values>0)|(d.cctv_strong.values>0),
        "cp>0&cs>0":lambda d:(d.cctv_policy.values>0)&(d.cctv_strong.values>0),
    }
    variants_names=list(variants)
    gates=list(RR.ALL_GATES); filters=list(RR.ALL_FILTERS)
    scores=["b1","zb1","p1","rc1"]
    out=[]; seen=set()
    for v in variants_names:
        for gate in gates:
            try: gm=RR.gate_mask_any(df,gate)
            except Exception: continue
            for filt in filters:
                try: fm=RR.filter_mask_any(df,filt)
                except Exception: continue
                for sc in scores:
                    col=f"{v}_{sc}"
                    if col not in df.columns: continue
                    for cname,cf in cvconds.items():
                        m=gm & fm & cf(df)
                        # threshold score>0 for zb/b/p; for b maybe no threshold? use >0 if score col available
                        if sc in ("zb1","b1","p1","rc1"):
                            m=m & (np.nan_to_num(df[col].values,nan=-9)>0)
                        n=int(m.sum())
                        if n<80: continue
                        # dedupe identical mask hash
                        h=hash(m.tobytes())
                        if h in seen: continue
                        seen.add(h)
                        try: r=L.evaluate(df,ctx,col,m,1,f"{v}|{gate}|{filt}|{sc}|{cname}")
                        except Exception: continue
                        if r: out.append(r)
    out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
    OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps([{k:r[k] for k in ("name","n","ex_win","cum","mdd")} for r in out[:20]],ensure_ascii=False,indent=2))

if __name__=="__main__": main()
