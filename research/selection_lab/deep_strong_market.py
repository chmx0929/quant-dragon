#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deep models trained only on strong-market samples (idx>0.5%, breadth>55%)."""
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
OUT=ROOT/"research/selection_lab/deep_strong_results.json"
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),("2026","20251231","20260101","20261127")]
TAB=["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct","turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
random.seed(7); np.random.seed(7); torch.manual_seed(7); torch.set_num_threads(2)
class CNN(nn.Module):
    def __init__(self,nf,nt):
        super().__init__(); self.c=nn.Sequential(nn.Conv1d(nf,32,3,padding=1),nn.ReLU(),nn.Conv1d(32,32,3,padding=1),nn.ReLU())
        self.t=nn.Sequential(nn.LayerNorm(nt),nn.Linear(nt,32),nn.ReLU()); self.h=nn.Sequential(nn.Linear(64,32),nn.ReLU(),nn.Linear(32,1))
    def forward(self,s,x): return self.h(torch.cat([self.c(s.transpose(1,2)).mean(-1),self.t(x)],1)).squeeze(-1)
class RNN(nn.Module):
    def __init__(self,nf,nt):
        super().__init__(); self.r=nn.LSTM(nf,32,num_layers=2,batch_first=True,dropout=.2)
        self.t=nn.Sequential(nn.LayerNorm(nt),nn.Linear(nt,32),nn.ReLU()); self.h=nn.Sequential(nn.Linear(64,32),nn.ReLU(),nn.Linear(32,1))
    def forward(self,s,x):
        o,_=self.r(s); return self.h(torch.cat([o[:,-1],self.t(x)],1)).squeeze(-1)

def train_predict(Xs,Xt,y,tr,te,kind,seed=7):
    torch.manual_seed(seed)
    random.seed(seed); np.random.seed(seed)
    ms=Xs[tr].mean((0,1),keepdims=True); ss=Xs[tr].std((0,1),keepdims=True)+1e-6
    mt=Xt[tr].mean(0,keepdims=True); st=Xt[tr].std(0,keepdims=True)+1e-6
    S=(Xs-ms)/ss; T=(Xt-mt)/st
    cut=int(len(tr)*.8); a=tr[:cut]; b=tr[cut:]
    def ten(idx): return torch.tensor(S[idx]),torch.tensor(T[idx]),torch.tensor(y[idx])
    st_,tt_,yy=ten(a); sv,tv,yv=ten(b)
    model=CNN(S.shape[2],T.shape[1]) if kind=="cnn" else RNN(S.shape[2],T.shape[1])
    opt=torch.optim.AdamW(model.parameters(),lr=1e-3,weight_decay=1e-3); lf=nn.MSELoss(); best=1e9; bad=0; bs=None
    for ep in range(30):
        model.train(); perm=torch.randperm(len(st_)); tot=0
        for i in range(0,len(st_),128):
            ix=perm[i:i+128]; opt.zero_grad(); l=lf(model(st_[ix],tt_[ix]),yy[ix]); l.backward(); nn.utils.clip_grad_norm_(model.parameters(),1); opt.step(); tot+=float(l)*len(ix)
        model.eval()
        with torch.no_grad(): v=float(lf(model(sv,tv),yv))
        if v<best-1e-7: best=v; bad=0; bs={k:z.clone() for k,z in model.state_dict().items()}
        else: bad+=1
        if bad>=6: break
    if bs: model.load_state_dict(bs)
    model.eval()
    with torch.no_grad(): return model(torch.tensor(S[te]),torch.tensor(T[te])).numpy().ravel()

def main():
    seq=pickle.loads(SEQ.read_bytes()); Xs=seq["X"].astype(np.float32); meta=seq["meta"]
    obj=pickle.loads(ROWS.read_bytes()); rows=pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]]); rows["signal_date"]=rows["signal_date"].astype(str)
    rmap={(str(r["signal_date"]),str(r["code"])):r for r in rows.to_dict("records")}
    keep=[]; Xt=[]; dates=[]; codes=[]
    for i,(day,code) in enumerate(meta):
        r=rmap.get((day,code))
        if not r: continue
        keep.append(i); Xt.append([float(r.get(k) if r.get(k) is not None else 0) for k in TAB]); dates.append(day); codes.append(code)
    Xs=Xs[np.array(keep)]; Xt=np.asarray(Xt,dtype=np.float32); dates=np.array(dates); codes=np.array(codes)
    mkt=pickle.loads(CACHE.read_bytes()); days=list(obj["days"]); di={d:i for i,d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro=B.TX._pro(); idx=pro.index_daily(ts_code="000001.SH",start_date=days[0],end_date=days[-1]).sort_values("trade_date")
    idxopen={str(r["trade_date"]):float(r["open"]) for _,r in idx.iterrows()}; idxpct={str(r["trade_date"]):float(r["pct_chg"]) for _,r in idx.iterrows()}
    breadth={d: float(np.mean([1.0 if float(q.get("pct_chg") or 0)>0 else 0.0 for q in mkt[d].values()])) for d in days if d in mkt}
    def label(h):
        out=[]
        for day,code in zip(dates,codes):
            i=di.get(str(day)); 
            if i is None or i+h+1>=len(days): out.append(np.nan); continue
            ed,xd=days[i+1],days[i+h+1]; q0=(mkt.get(ed) or {}).get(code); q1=(mkt.get(xd) or {}).get(code)
            if not q0 or not q1: out.append(np.nan); continue
            try: out.append((float(q1["open"])/float(q0["open"])-1)-(idxopen[xd]/idxopen[ed]-1))
            except (KeyError,TypeError,ValueError): out.append(np.nan)
        return np.asarray(out,dtype=np.float32)
    labels={h:label(h) for h in (1,3)}
    strong=np.array([idxpct.get(d,0)>0.5 and breadth.get(d,0)>0.55 for d in dates])
    res=[]; preds_out={}
    for kind in ("cnn","rnn"):
        for h in (1,3):
            preds={}
            for fname,tr_end,ts,te in FOLDS:
                trm=(dates<=tr_end)&np.isfinite(labels[h])&strong
                tem=(dates>=ts)&(dates<=te)&(dates<=te)&strong
                if trm.sum()<100 or tem.sum()<10: continue
                ps=[]
                for seed in (7,17,27):
                    ps.append(train_predict(Xs,Xt,labels[h],np.where(trm)[0],np.where(tem)[0],kind,seed))
                p=np.mean(ps,axis=0)
                for j,pr in zip(np.where(tem)[0],p): preds[(str(dates[j]),str(codes[j]))]=float(pr)
            sig={}
            for (day,code),sc in preds.items():
                r=rmap.get((day,code)); k=di.get(day)
                if not r or k is None: continue
                if k not in sig or sc>sig[k][0]: sig[k]=(sc,[{"code":code,"theme":r.get("theme"),"signal_date":day,"amount_yuan":float(r.get("amount_yuan") or 0)}])
            preds_out[f"{kind}_h{h}"]={"preds":dict(preds)}
            if not sig: continue
            sim=simulate(days,mkt,{k:v[1] for k,v in sig.items()},ShortConfig(hold_days=h,capital=1_000_000,max_positions=1,per_theme=1,stop_pct=0.0,exit_mode="open"))
            ex=[]
            for t in sim["trades"]:
                ed=str(t.get("entry_date")); xd=str(t.get("exit_date"))
                if ed not in idxopen or xd not in idxopen: continue
                ex.append(float(t["exit_price"])/float(t["entry_price"])-1-(idxopen[xd]/idxopen[ed]-1))
            ex=np.asarray(ex,dtype=float)
            res.append({"model":kind,"hold":h,"n":sim["n_trades"],"cum":sim["return_pct"],"mdd":sim["max_drawdown_pct"],
                        "raw_win":sim["win_pct"],"ex_win":round(float((ex>0).mean())*100,1) if len(ex) else None,
                        "ex_mean":round(float(ex.mean())*100,3) if len(ex) else None})
            print(res[-1])
    OUT.write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding="utf-8")
    (ROOT/"research/selection_lab/deep_strong_preds.pkl").write_bytes(pickle.dumps(preds_out,protocol=4))
    print(json.dumps(sorted(res,key=lambda x:-(x["ex_win"] or 0)),ensure_ascii=False,indent=2))
if __name__=="__main__": main()
