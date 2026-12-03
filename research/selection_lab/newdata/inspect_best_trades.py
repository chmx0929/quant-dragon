#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inspect trades of n82 61.0% candidate."""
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
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")); mn=load(ROOT/"research/selection_lab/newdata/major_news_daily.pkl"); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 mask=base & (np.nan_to_num(df.llm.values,nan=-9)>=1) & (df.cvpol.values>=1) & (np.nan_to_num(df.vl.values,nan=-9)>np.nan_to_num(df.vf.values,nan=9))
 sig=E.top1_signals(df,ctx,"v3_regbal_zb1",mask); out=E.run_signals(ctx,sig,1)
 rmap={(str(r.day),str(r.code)):r for _,r in df.iterrows()}
 trades=[]
 for t in out["trades"]:
  day=str(t.get("signal_date")); code=str(t.get("code")); r=rmap.get((day,code));
  if r is None: continue
  trades.append({"signal_date":day,"code":code,"ret":t.get("ret"),"excess":t.get("excess"),"row":{k:(float(r[k]) if isinstance(r[k],(int,float,np.floating)) and np.isfinite(r[k]) else None) for k in ["pct","turnover","atr_pct","mom3","dist20","heat","rel_pct","v3_regbal_zb1","llm","cvpol","vl","vf","c3_rank"]}})
 print("n",len(trades),"exwin",out["ex_win"])
 for x in trades:
  # compute excess from row? not available; use ex1/entry via ctx
  pass
 # print all with features; winner indicator unknown; use ex1 label from df? map
 for x in trades:
  r=rmap[(x["signal_date"],x["code"])]; x["ex1"]=float(r.get("ex1")) if "ex1" in r and np.isfinite(r.get("ex1")) else None
 losers=[x for x in trades if x["ex1"] is not None and x["ex1"]<=0]
 winners=[x for x in trades if x["ex1"] is not None and x["ex1"]>0]
 print("wins",len(winners),"losses",len(losers))
 for x in losers: print("LOSS",json.dumps(x,ensure_ascii=False,default=float))
 # feature ranges winners vs losers
 for k in ["pct","turnover","atr_pct","mom3","dist20","heat","rel_pct","llm","cvpol","vl","vf","c3_rank"]:
  w=[x["row"][k] for x in winners if x["row"][k] is not None]; l=[x["row"][k] for x in losers if x["row"][k] is not None]
  if w and l: print(k,"w",round(float(np.mean(w)),3),"l",round(float(np.mean(l)),3))

if __name__=="__main__": main()
