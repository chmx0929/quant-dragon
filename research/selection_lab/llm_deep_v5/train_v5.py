#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Train llm_deep_v4: 5 seeds, 3 walk-forward folds, flow static features."""
from __future__ import annotations
import argparse,pickle,sys,time
from pathlib import Path
import numpy as np
import torch
ROOT=Path(r"E:/quant-dragon")
sys.path.insert(0,str(ROOT/"research/selection_lab/llm_deep"))
import deep_model as DM
PANEL=ROOT/"research/selection_lab/llm_deep_v5/panel_v5.pkl"
OUT=ROOT/"research/selection_lab/llm_deep_v5"
torch.set_num_threads(2)
FOLDS=DM.FOLDS

def main():
 ap=argparse.ArgumentParser(); ap.add_argument("--seed",type=int,required=True); ap.add_argument("--codes-per-day",type=int,default=200); args=ap.parse_args()
 panel=pickle.loads(PANEL.read_bytes()); nstat=panel["STAT"].shape[2]
 print("seed",args.seed,"nstat",nstat,flush=True)
 preds={}
 for name,tr_end,ts,te in FOLDS:
  t0=time.time()
  Xb=DM.build_broad(panel,tr_end,args.codes_per_day,args.seed)
  print("broad",name,Xb[0].shape,round(time.time()-t0),flush=True)
  model=DM.Net(nseq=8,nstat=nstat,nctx=11)
  model=DM.train_stage(model,Xb[0],Xb[1],Xb[2],Xb[3],Xb[4],Xb[5],seed=args.seed,epochs=8,lr=1.5e-3,bs=512)
  Xc=DM.build_cand_train(panel,tr_end)
  print("ft",name,Xc[0].shape,round(time.time()-t0),flush=True)
  model=DM.train_stage(model,Xc[0],Xc[1].astype(np.float32),((Xc[2]-Xb[6][0])/Xb[6][1]).astype(np.float32),Xc[3],Xc[4],np.ones(len(Xc[0]),np.float32),seed=args.seed,epochs=10,lr=3e-4,bs=256,val_frac=0.3,val_metric=True,cd=Xc[5])
  days=panel["days"]; cd=panel["cand_day"]; i_ts=int(np.searchsorted(days,ts)); i_te=int(np.searchsorted(days,te,side="right"))-1
  m=(cd>=i_ts)&(cd<=i_te)
  idx,Xs,Xst,Xc2=DM.predict(model,panel,Xb[6],m)
  regs=[]; probs=[]
  with torch.no_grad():
   for i in range(0,len(idx),8192):
    sl=slice(i,i+8192); r,l=model(torch.tensor(Xs[sl]),torch.tensor(Xst[sl]),torch.tensor(Xc2[sl])); regs.append(r.numpy()); probs.append(torch.sigmoid(l).numpy())
  preds[name]={"idx":idx,"reg":np.concatenate(regs),"prob":np.concatenate(probs),"tr_end":tr_end,"ts":ts,"te":te,"seed":args.seed,"nstat":nstat,"n_train":int(len(Xb[0])),"n_ft":int(len(Xc[0])),"elapsed_s":round(time.time()-t0,1)}
  OUT.mkdir(parents=True,exist_ok=True); (OUT/f"preds_s{args.seed}.pkl").write_bytes(pickle.dumps(preds,protocol=4))
  print("fold",name,"done",len(idx),round(time.time()-t0),flush=True)
if __name__=="__main__": main()
