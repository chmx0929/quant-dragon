#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Best n82 config across hold1/2/3."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
def load(p):
 try: return pickle.loads(Path(p).read_bytes())
 except Exception: return {}
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 base &= (np.nan_to_num(df.llm.values,nan=-9)>=1) & (df.cvpol.values>=1) & (np.nan_to_num(df.vl.values,nan=-9)>np.nan_to_num(df.vf.values,nan=9))
 res=[]
 for hold in (1,2,3):
  sig=E.top1_signals(df,ctx,"v3_regbal_zb1",base)
  out=E.run_signals(ctx,sig,hold)
  res.append({"hold":hold,"n":out["n"],"ex_win":out["ex_win"],"cum":out["cum"],"mdd":out["mdd"],"raw_win":out["raw_win"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in [{"name":fname,**L.run_signals(ctx,{k:v for k,v in sig.items() if ts<=ctx.rows_days[k]<=te},hold)} for fname,tr_end,ts,te in L.FOLDS]]})
 print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=="__main__": main()
