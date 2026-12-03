#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deep sequence model sweep: top1/day, hold1/2/3, relative-SSE win."""
from __future__ import annotations
import json, math, pickle, random
from pathlib import Path
import numpy as np, pandas as pd, torch
import torch.nn as nn
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT=Path(r"E:/quant-dragon")
SEQ=ROOT/"research/selection_lab/seq_data.pkl"
ROWS=ROOT/"research/selection_lab/rows_prod.pkl"
CACHE=ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
OUT=ROOT/"research/selection_lab/deep_sweep_results.json"
PRED=ROOT/"research/selection_lab/deep_sweep_preds.pkl"
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]
TAB=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
random.seed(7); np.random.seed(7); torch.manual_seed(7); torch.set_num_threads(2)

class RNNNet(nn.Module):
    def __init__(self,nf,nt,kind="lstm",h=32):
        super().__init__()
        rnn=nn.LSTM if kind=="lstm" else nn.GRU
        self.rnn=rnn(nf,h,num_layers=2,batch_first=True,dropout=.2)
        self.tab=nn.Sequential(nn.LayerNorm(nt),nn.Linear(nt,32),nn.ReLU(),nn.Dropout(.2))
        self.head=nn.Sequential(nn.Linear(h+32,32),nn.ReLU(),nn.Dropout(.2),nn.Linear(32,1))
    def forward(self,s,t):
        o,_=self.rnn(s); return self.head(torch.cat([o[:,-1],self.tab(t)],1)).squeeze(-1)

class CNNNet(nn.Module):
    def __init__(self,nf,nt):
        super().__init__()
        self.cnn=nn.Sequential(nn.Conv1d(nf,32,3,padding=1),nn.ReLU(),nn.Conv1d(32,32,3,padding=1),nn.ReLU())
        self.tab=nn.Sequential(nn.LayerNorm(nt),nn.Linear(nt,32),nn.ReLU())
        self.head=nn.Sequential(nn.Linear(64,32),nn.ReLU(),nn.Linear(32,1))
    def forward(self,s,t):
        z=self.cnn(s.transpose(1,2)).mean(-1); return self.head(torch.cat([z,self.tab(t)],1)).squeeze(-1)

class TrNet(nn.Module):
    def __init__(self,nf,nt,d=32):
        super().__init__()
        self.proj=nn.Linear(nf,d)
        layer=nn.TransformerEncoderLayer(d_model=d,nhead=4,dim_feedforward=64,dropout=.2,batch_first=True)
        self.encoder=nn.TransformerEncoder(layer,num_layers=2)
        self.tab=nn.Sequential(nn.LayerNorm(nt),nn.Linear(nt,32),nn.ReLU())
        self.head=nn.Sequential(nn.Linear(d+32,32),nn.ReLU(),nn.Linear(32,1))
    def forward(self,s,t):
        z=self.encoder(self.proj(s)).mean(1); return self.head(torch.cat([z,self.tab(t)],1)).squeeze(-1)

def train_eval(Xs,Xt,y,tr,te,kind,seed=7):
    torch.manual_seed(seed); np.random.seed(seed)
    mu_s=Xs[tr].mean((0,1),keepdims=True); sd_s=Xs[tr].std((0,1),keepdims=True)+1e-6
    mu_t=Xt[tr].mean(0,keepdims=True); sd_t=Xt[tr].std(0,keepdims=True)+1e-6
    S=(Xs-mu_s)/sd_s; T=(Xt-mu_t)/sd_t
    # last 20% of train as val
    cut=int(len(tr)*.8); trn=tr[:cut]; val=tr[cut:]
    st=torch.tensor(S[trn]); tt=torch.tensor(T[trn]); yt=torch.tensor(y[trn])
    sv=torch.tensor(S[val]); tv=torch.tensor(T[val]); yv=torch.tensor(y[val])
    if kind=="lstm": model=RNNNet(S.shape[2],T.shape[1],"lstm")
    elif kind=="gru": model=RNNNet(S.shape[2],T.shape[1],"gru")
    elif kind=="cnn": model=CNNNet(S.shape[2],T.shape[1])
    else: model=TrNet(S.shape[2],T.shape[1])
    opt=torch.optim.AdamW(model.parameters(),lr=1e-3,weight_decay=1e-3)
    lossf=nn.MSELoss(); best=1e9; bad=0; best_state=None
    for ep in range(20):
        model.train(); perm=torch.randperm(len(st)); tot=0
        for i in range(0,len(st),128):
            ix=perm[i:i+128]; opt.zero_grad(); loss=lossf(model(st[ix],tt[ix]),yt[ix]); loss.backward(); nn.utils.clip_grad_norm_(model.parameters(),1.0); opt.step(); tot+=float(loss)*len(ix)
        model.eval()
        with torch.no_grad(): vl=float(lossf(model(sv,tv),yv))
        if vl<best-1e-6: best=vl; bad=0; best_state={k:v.clone() for k,v in model.state_dict().items()}
        else: bad+=1
        if bad>=5: break
    if best_state: model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad(): pred=model(torch.tensor(S[te]),torch.tensor(T[te])).numpy().ravel()
    return pred

def main():
    seq=pickle.loads(SEQ.read_bytes()); Xs=seq["X"].astype(np.float32); meta=seq["meta"]
    obj=pickle.loads(ROWS.read_bytes()); rows=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); rows["signal_date"]=rows["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in rows.to_dict("records")}
    keep=[]; Xtab=[]; dates=[]; codes=[]
    for i,(day,code) in enumerate(meta):
        r=rmap.get((day,code))
        if r is None: continue
        keep.append(i); Xtab.append([float(r.get(f) if r.get(f) is not None else 0.0) for f in TAB]); dates.append(day); codes.append(code)
    keep=np.array(keep); Xs=Xs[keep]; Xt=np.asarray(Xtab,dtype=np.float32); dates=np.array(dates); codes=np.array(codes)
    print("aligned",len(Xs))
    mkt=pickle.loads(CACHE.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}
    def label(h):
        out=[]
        for day,code in zip(dates,codes):
            i=di.get(str(day)); 
            if i is None or i+h+1>=len(days): out.append(np.nan); continue
            ed,xd=days[i+1],days[i+h+1]; q0=(mkt.get(ed) or {}).get(code); q1=(mkt.get(xd) or {}).get(code)
            if not q0 or not q1: out.append(np.nan); continue
            try:
                e=float(q0.get("open") or 0); x=float(q1.get("open") or 0); ie=idxopen.get(ed); ix=idxopen.get(xd)
                out.append((x/e-1)-(ix/ie-1) if e>0 and x>0 and ie and ix else np.nan)
            except (TypeError,ValueError): out.append(np.nan)
        return np.asarray(out,dtype=np.float32)
    labels={h:label(h) for h in (1,2,3)}
    results=[]; preds_out={}
    for kind in ("lstm","gru","cnn","tr"):
        for h in (1,2,3):
            y=labels[h]; preds={}
            for fname,tr_end,ts,te in FOLDS:
                trm=(dates<=tr_end)&np.isfinite(y); tem=(dates>=ts)&(dates<=te)
                if trm.sum()<200 or tem.sum()<20: continue
                p=train_eval(Xs,Xt,y,np.where(trm)[0],np.where(tem)[0],kind)
                for j,pr in zip(np.where(tem)[0],p): preds[(str(dates[j]),str(codes[j]))]=float(pr)
            # simulate top1
            sig={}
            for (day,code),sc in preds.items():
                r=rmap.get((day,code)); 
                if not r: continue
                k=di.get(day)
                if k is None: continue
                if k not in sig or sc>sig[k][0]: sig[k]=(sc,[{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}])
            if not sig: continue
            signals={k:v[1] for k,v in sig.items()}
            out=simulate(days,mkt,signals,ShortConfig(hold_days=h,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            ex=[]
            for t in out["trades"]:
                ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                if ed not in idxopen or xd not in idxopen: continue
                ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
            ex=np.asarray(ex,dtype=float)
            results.append({"model":kind,"hold":h,"n":out["n_trades"],"cum":out["return_pct"],"mdd":out["max_drawdown_pct"],
                            "raw_win":out["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                            "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
            preds_out[f"{kind}_h{h}"]={"preds":preds,"results":results[-1]}
            print(results[-1])
    results.sort(key=lambda x:(-(x["ex_win"] or 0),-(x["cum"] or -999)))
    OUT.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    PRED.write_bytes(pickle.dumps(preds_out,protocol=4))
    print(json.dumps(results[:15],ensure_ascii=False,indent=2))

if __name__=="__main__": main()
