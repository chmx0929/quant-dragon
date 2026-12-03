#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build cyq / stk_factor / hsgt_top10 features."""
from __future__ import annotations
import pickle
from pathlib import Path
import numpy as np,pandas as pd
D=Path(r"E:/quant-dragon/research/selection_lab/newdata")
def concat(n):
 rows=pickle.loads((D/f"{n}.pkl").read_bytes()); return pd.concat(rows,ignore_index=True) if rows else pd.DataFrame()
def main():
 cy=concat("cyq_perf")
 cy["trade_date"]=cy.trade_date.astype(str); cy["ts_code"]=cy.ts_code.astype(str)
 cy["cyq_winner"]=cy.winner_rate
 cy["cyq_cost_ratio"]=cy.cost_50pct/cy.weight_avg.replace(0,np.nan)
 cy["cyq_spread"]=(cy.cost_95pct-cy.cost_5pct)/cy.weight_avg.replace(0,np.nan)
 base=cy[["trade_date","ts_code","cyq_winner","cyq_cost_ratio","cyq_spread","weight_avg"]].rename(columns={"weight_avg":"cyq_avg"})
 sf=concat("stk_factor")
 sf["trade_date"]=sf.trade_date.astype(str); sf["ts_code"]=sf.ts_code.astype(str)
 sf["macd_norm"]=sf.macd/sf.close.replace(0,np.nan)
 sf["rsi6"]=sf.rsi_6; sf["rsi12"]=sf.rsi_12; sf["kdj_j"]=sf.kdj_j; sf["cci"]=sf.cci
 sf["boll_pos"]=(sf.close-sf.boll_lower)/(sf.boll_upper-sf.boll_lower).replace(0,np.nan)
 base=base.merge(sf[["trade_date","ts_code","macd_norm","rsi6","rsi12","kdj_j","cci","boll_pos"]],on=["trade_date","ts_code"],how="left")
 hs=concat("hsgt_top10")
 if len(hs):
  g=hs.groupby(["trade_date","ts_code"]).agg(hsgt_net=("net_amount","sum"),hsgt_amt=("amount","sum"),hsgt_rank=("rank","min")).reset_index()
  g["trade_date"]=g.trade_date.astype(str); g["ts_code"]=g.ts_code.astype(str)
  base=base.merge(g,on=["trade_date","ts_code"],how="left")
 print("rows",len(base),list(base.columns),flush=True)
 (D/"tech_features.pkl").write_bytes(pickle.dumps(base,protocol=4)); print("saved",flush=True)
if __name__=="__main__": main()
