#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate major-news daily gates on best deep+LLM config."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep_regime")); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import run_regime as R, regime_lib as L, eval_lib as E
OUT=ROOT/"research/selection_lab/newdata/major_news_gate.json"
def main():
 panel=L.load_panel(); df=L.cand_frame(panel); ctx=E.Ctx(); preds=pickle.loads((L.OUTDIR/"regime_preds.pkl").read_bytes()); variants=R.attach_preds(df,preds); R.add_scores(df,variants)
 nd=pickle.loads((ROOT/"research/selection_lab/newdata/major_news_daily.pkl").read_bytes())
 def v(d,k,dflt=0): return (nd.get(str(d)) or {}).get(k,dflt)
 df["mn_pos"]=df.day.map(lambda d:v(d,"pos",0)); df["mn_strong"]=df.day.map(lambda d:v(d,"strong",0)); df["mn_policy"]=df.day.map(lambda d:v(d,"policy",0)); df["mn_score"]=df.day.map(lambda d:v(d,"score",0)); df["mn_neg"]=df.day.map(lambda d:v(d,"neg",0))
 base=R.L.gate_mask(df,"gate_baseline") & R.L.filter_mask(df,"f_no_zombie") & (df["v3_regbal_zb1"].values>0)
 conds={
  "none":lambda d:np.ones(len(d),bool),
  "mn_pos>0":lambda d:d.mn_pos.values>0,
  "mn_policy>0":lambda d:d.mn_policy.values>0,
  "mn_policy>=5":lambda d:d.mn_policy.values>=5,
  "mn_policy>=10":lambda d:d.mn_policy.values>=10,
  "mn_strong>0":lambda d:d.mn_strong.values>0,
  "mn_strong>=3":lambda d:d.mn_strong.values>=3,
  "mn_score>0":lambda d:d.mn_score.values>0,
  "mn_score>0.05":lambda d:d.mn_score.values>0.05,
  "mn_neg==0":lambda d:d.mn_neg.values==0,
  "mn_pos>mn_neg":lambda d:d.mn_pos.values>d.mn_neg.values,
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
