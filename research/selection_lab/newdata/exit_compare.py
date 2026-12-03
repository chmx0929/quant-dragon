#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Best config with close exit instead of open exit."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
from quant.backtest.short_horizon import ShortConfig, simulate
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
 sig=E.top1_signals(df,ctx,"v3_regbal_zb1",base)
 for mode in ("open","close"):
  for hold in (1,2,3):
   sim=simulate(ctx.rows_days,ctx.mkt,sig,ShortConfig(hold_days=hold,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode=mode))
   ex=[]
   for t in sim["trades"]:
    ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
    if ed not in ctx.idxopen or xd not in ctx.idxopen: continue
    ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(ctx.idxopen[xd]/ctx.idxopen[ed]-1))
   ex=np.asarray(ex,float)
   print(mode,"hold",hold,"n",sim["n_trades"],"exwin",round(float((ex>0).mean())*100,1) if len(ex) else None,"cum",sim["return_pct"],"mdd",sim["max_drawdown_pct"])
if __name__=="__main__": main()
