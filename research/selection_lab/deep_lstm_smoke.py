#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smoke-train an LSTM on 20-day sequences; proves torch CPU is usable."""
from __future__ import annotations
import json, pickle, random
from pathlib import Path
import numpy as np, torch
import torch.nn as nn

ROOT=Path(r"E:/quant-dragon")
SEQ=ROOT/"research/selection_lab/seq_data.pkl"
OUT=ROOT/"research/selection_lab/lstm_smoke_result.json"
MODEL=ROOT/"data/models/selection_lstm_smoke.pt"

class LSTMNet(nn.Module):
    def __init__(self, nf, h=32):
        super().__init__()
        self.lstm=nn.LSTM(nf,h,num_layers=2,batch_first=True,dropout=0.2)
        self.head=nn.Sequential(nn.LayerNorm(h),nn.Linear(h,16),nn.ReLU(),nn.Linear(16,1))
    def forward(self,x):
        out,_=self.lstm(x)
        return self.head(out[:,-1]).squeeze(-1)

def main():
    random.seed(7); np.random.seed(7); torch.manual_seed(7)
    d=pickle.loads(SEQ.read_bytes()); X=d["X"].astype(np.float32); y=d["y2"].astype(np.float32)
    dates=np.array([m[0] for m in d["meta"]])
    tr=dates<="20251231"; te=dates>="20260101"
    mu=X[tr].mean(axis=(0,1),keepdims=True); sd=X[tr].std(axis=(0,1),keepdims=True)+1e-6
    Xn=(X-mu)/sd
    xt=torch.tensor(Xn[tr]); yt=torch.tensor(y[tr]).view(-1)
    xv=torch.tensor(Xn[te]); yv=torch.tensor(y[te]).view(-1)
    model=LSTMNet(X.shape[2]); opt=torch.optim.Adam(model.parameters(),lr=1e-3,weight_decay=1e-4)
    lossf=nn.MSELoss(); n=len(xt); bs=128; epochs=12
    for ep in range(epochs):
        model.train(); perm=torch.randperm(n); tot=0.0
        for i in range(0,n,bs):
            idx=perm[i:i+bs]; opt.zero_grad(); loss=lossf(model(xt[idx]),yt[idx]); loss.backward(); opt.step(); tot+=float(loss)*len(idx)
        model.eval()
        with torch.no_grad(): vl=float(lossf(model(xv),yv))
        print(f"epoch {ep+1}/{epochs} train {tot/n:.6f} val {vl:.6f}")
    model.eval()
    with torch.no_grad(): pred=model(xv).numpy().ravel()
    test_dates=dates[te]
    picks=[]
    for day in sorted(set(test_dates)):
        mask=test_dates==day; idxs=np.where(mask)[0]
        j=idxs[int(np.argmax(pred[idxs]))]
        picks.append((day,y[te][j],pred[j]))
    raw=np.array([p[1] for p in picks])
    out={"torch":torch.__version__,"cuda":torch.cuda.is_available(),"rows":len(X),"train":int(tr.sum()),"test":int(te.sum()),
         "epochs":epochs,"val_mse":round(vl,6),"top1_days":len(picks),
         "top1_mean_excess_pct":round(float(raw.mean())*100,3),
         "top1_excess_win_pct":round(float((raw>0).mean())*100,1)}
    torch.save({"model":model.state_dict(),"mu":mu,"sd":sd,"features":d["features"]},MODEL)
    OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(out,ensure_ascii=False,indent=2))

if __name__=="__main__": main()
