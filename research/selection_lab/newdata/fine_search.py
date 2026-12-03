#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fine filter search around n82 61.0% candidate."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, regime_rules as RR, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/fine_search.json"
def load(p):
 try: return pickle.loads(Path(p).read_bytes())
 except Exception: return {}
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 ns=json.loads((ROOT/"research/selection_lab/newdata/llm_daily_scores.json").read_text(encoding="utf-8")); mn=load(ROOT/"research/selection_lab/newdata/major_news_daily.pkl"); cv=load(ROOT/"research/selection_lab/newdata/cctv_daily.pkl"); mp=load(ROOT/"research/selection_lab/newdata/stk_mins_daily.pkl")
 df["llm"]=df.day.map(lambda d: ns.get(str(d),np.nan)); df["mnpol"]=df.day.map(lambda d:(mn.get(str(d)) or {}).get("policy",0)); df["cvpol"]=df.day.map(lambda d:(cv.get(str(d)) or {}).get("policy",0))
 def mv(d,c,k):
  v=mp.get((str(d),str(c))); names=["first","last","day","cp","vwap","range","vf","vl","hi"]
  return v[names.index(k)] if v is not None else np.nan
 df["vl"]=[mv(r.day,r.code,"vl") for _,r in df.iterrows()]; df["vf"]=[mv(r.day,r.code,"vf") for _,r in df.iterrows()]
 RR._ensure(df)
 base=RR.gate_mask_any(df,"gate_all") & RR.filter_mask_any(df,"f_no_chase_mom3") & (np.nan_to_num(df["v3_regbal_zb1"].values,nan=-9)>0)
 out=[]
 # focused conditions, one extra filter at a time and pair combos
 def ev(name,m):
  if m.sum()<80: return
  try: r=L.evaluate(df,ctx,"v3_regbal_zb1",m,1,name)
  except Exception: return
  if r and r.get("n",0)>=80: out.append(r)
 for tllm in (0,1,2):
  for tcv in (0,1,2,3):
   for tvr in (1.0,1.05,1.1,1.2,1.5):
    m=base & (np.nan_to_num(df.llm.values,nan=-9)>=tllm) & (df.cvpol.values>=tcv) & (np.nan_to_num(df.vl.values,nan=-9)>tvr*np.nan_to_num(df.vf.values,nan=9))
    ev(f"llm>={tllm}|cv>={tcv}|vr{tvr}",m)
 # single feature cap/floor
 for col,vals,op in [("atr_pct",[4,4.5,5,5.5,6],"<"),("turnover",[8,10,12,15],"<"),("pct",[0,2,3,4],"<"),("mom3",[0,3,5,8],"<"),("dist20",[0,2,4,6],"<"),("heat",[2,3,5,8],">="),("rel_pct",[-2,0,2],"<")]:
  for v in vals:
   m=base & ((df[col].values<v) if op=="<" else (df[col].values>=v))
   ev(f"{col}{op}{v}",m)
 # combine best single filters with base condition
 for col,vals,op in [("atr_pct",[4.5,5,5.5,6],"<"),("turnover",[8,10,12],"<"),("pct",[0,2,3],"<"),("mom3",[0,3,5],"<"),("dist20",[0,2,4],"<")]:
  for v in vals:
   for tllm in (0,1):
    for tcv in (0,1):
     cond=(df[col].values<v) if op=="<" else (df[col].values>=v)
     m=base & cond & (np.nan_to_num(df.llm.values,nan=-9)>=tllm) & (df.cvpol.values>=tcv) & (np.nan_to_num(df.vl.values,nan=-9)>np.nan_to_num(df.vf.values,nan=9))
     ev(f"{col}<{v}|llm>={tllm}|cv>={tcv}",m)
 out.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["n"] or 0)))
 OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 print(json.dumps([{"name":r["name"],"n":r["n"],"ex_win":r["ex_win"],"cum":r["cum"],"mdd":r["mdd"],"folds":[(f["name"],f["n"],f["ex_win"]) for f in r["folds"]]} for r in out[:20]],ensure_ascii=False,indent=2))
if __name__=="__main__": main()
