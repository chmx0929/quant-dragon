#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Evaluate pre-registered llm_deep_v4 5-seed rank ensemble."""
from __future__ import annotations
import json,pickle,sys
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import eval_lib as E
PANEL=ROOT/"research/selection_lab/llm_deep_v5/panel_v5.pkl"; OUT=ROOT/"research/selection_lab/llm_deep_v5/results.json"
SEEDS=[7,8,9,10,11]
def build_df(panel):
 days=panel["days"]; cd=panel["cand_day"]; cc=panel["cand_code"]
 df=pd.DataFrame(panel["cand"]); df["day_idx"]=cd; df["code_idx"]=cc; df["day"]=[days[i] for i in cd]
 C=panel["CTX"]; cn=panel["CTX_names"]
 for j,n in enumerate(cn): df["d_"+n]=C[cd,j]
 df["idx_pct"]=df["d_idx_pct"]; df["breadth"]=df["d_breadth"]
 for h in (1,2,3): df[f"ex{h}"]=panel["EX"][h][cd,cc]
 df["fold"]=None
 for name,tr_end,ts,te in E.FOLDS: df.loc[(df.day>=ts)&(df.day<=te),"fold"]=name
 return df
def attach(df,seed):
 d=pickle.loads((ROOT/f"research/selection_lab/llm_deep_v5/preds_s{seed}.pkl").read_bytes())
 # dict fold -> record
 for fold,rec in d.items():
  idx=np.asarray(rec["idx"],int); df.loc[idx,f"r1_s{seed}"]=rec["reg"][:,0]; df.loc[idx,f"p1_s{seed}"]=rec["prob"][:,0]
 df[f"b1_s{seed}"]=0.5*df[f"r1_s{seed}"]+0.5*(2*df[f"p1_s{seed}"]-1)
 df[f"b1_s{seed}"]=df[f"b1_s{seed}"].astype(float)
 df[f"rk_s{seed}"]=df.groupby("day")[f"b1_s{seed}"].rank(pct=True)
 return df
def eval_score(df,ctx,col,mask,hold,name):
 sig=E.top1_signals(df,ctx,col,mask)
 if not sig: return None
 folds=[]
 for fname,tr_end,ts,te in E.FOLDS:
  sm={k:v for k,v in sig.items() if ts<=ctx.rows_days[k]<=te}
  r=E.run_signals(ctx,sm,hold); folds.append({"name":fname,**{k:v for k,v in r.items() if k!="trades"}})
 tot=E.run_signals(ctx,sig,hold)
 return {"name":name,"n":tot["n"],"ex_win":tot["ex_win"],"ex_mean":tot["ex_mean"],"cum":tot["cum"],"mdd":tot["mdd"],"raw_win":tot["raw_win"],"signals":tot["signals"],"folds":folds}
def main():
 panel=pickle.loads(PANEL.read_bytes()); df=build_df(panel); ctx=E.Ctx()
 for s in SEEDS: df=attach(df,s)
 df["ens_b1"]=np.nanmean(np.vstack([df[f"rk_s{s}"].values for s in SEEDS]),0)
 gate=(df.idx_pct.values>0.5)&(df.breadth.values>0.55)
 res={"preregistered":"PREREGISTERED.json","config":"mean 5-seed h1 blend rank; gate_baseline; top1; hold1; no score threshold","seeds":{},"ensemble":None}
 for s in SEEDS:
  r=eval_score(df,ctx,f"b1_s{s}",gate,1,f"seed{s}")
  res["seeds"][str(s)]=r; print("seed",s,r["n"],r["ex_win"],r["cum"],r["mdd"],flush=True)
 ens=eval_score(df,ctx,"ens_b1",gate,1,"5seed_rank_ensemble"); res["ensemble"]=ens
 print("ENSEMBLE",ens["n"],ens["ex_win"],ens["cum"],ens["mdd"],flush=True)
 print("folds",[(f["name"],f["n"],f["ex_win"]) for f in ens["folds"]],flush=True)
 res["pass"]=bool(ens and ens["n"]>=80 and ens["ex_win"] is not None and ens["ex_win"]>61.3 and all((f["ex_win"] or 0)>=45 for f in ens["folds"]))
 OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
 print("PASS",res["pass"],flush=True)
if __name__=="__main__": main()
