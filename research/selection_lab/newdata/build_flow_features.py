#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build daily Tushare VIP flow features as one DataFrame."""
from __future__ import annotations
import pickle
from pathlib import Path
import numpy as np,pandas as pd
ROOT=Path(r"E:/quant-dragon"); D=ROOT/"research/selection_lab/newdata"
def concat(name):
 rows=pickle.loads((D/f"{name}.pkl").read_bytes()); return pd.concat(rows,ignore_index=True) if rows else pd.DataFrame()
def main():
 mf=concat("moneyflow_dc")
 mf=mf[["trade_date","ts_code","net_amount_rate","buy_elg_amount_rate","buy_lg_amount_rate","buy_md_amount_rate","buy_sm_amount_rate"]].copy()
 mf["main_rate"]=mf.buy_elg_amount_rate.fillna(0)+mf.buy_lg_amount_rate.fillna(0)
 mf=mf.rename(columns={"net_amount_rate":"dc_net_rate","buy_elg_amount_rate":"dc_elg","buy_lg_amount_rate":"dc_lg","buy_md_amount_rate":"dc_md","buy_sm_amount_rate":"dc_sm"})
 mf["trade_date"]=mf.trade_date.astype(str); mf["ts_code"]=mf.ts_code.astype(str)
 base=mf.drop_duplicates(["trade_date","ts_code"])
 tl=concat("top_list")
 if len(tl):
  g=tl.groupby(["trade_date","ts_code"]).agg(top_flag=("ts_code","size"),top_net=("net_amount","sum"),top_net_rate=("net_rate","mean"),top_amount_rate=("amount_rate","mean")).reset_index()
  g["trade_date"]=g.trade_date.astype(str); g["ts_code"]=g.ts_code.astype(str)
  base=base.merge(g,on=["trade_date","ts_code"],how="left")
 ti=concat("top_inst")
 if len(ti):
  g=ti.groupby(["trade_date","ts_code"]).agg(inst_net=("net_buy","sum"),inst_n=("exalter","size")).reset_index()
  g["trade_date"]=g.trade_date.astype(str); g["ts_code"]=g.ts_code.astype(str)
  base=base.merge(g,on=["trade_date","ts_code"],how="left")
 hk=concat("hk_hold")
 if len(hk):
  g=hk[["trade_date","ts_code","ratio","vol"]].rename(columns={"ratio":"hk_ratio","vol":"hk_vol"})
  g["trade_date"]=g.trade_date.astype(str); g["ts_code"]=g.ts_code.astype(str)
  base=base.merge(g,on=["trade_date","ts_code"],how="left")
 mg=concat("margin_detail")
 if len(mg):
  g=mg[["trade_date","ts_code","rzrqye","rzye","rqye"]].rename(columns={"rzrqye":"mg_rzrqye","rzye":"mg_rzye","rqye":"mg_rqye"})
  g["trade_date"]=g.trade_date.astype(str); g["ts_code"]=g.ts_code.astype(str)
  base=base.merge(g,on=["trade_date","ts_code"],how="left")
 print("rows",len(base),"cols",list(base.columns),flush=True)
 (D/"flow_features.pkl").write_bytes(pickle.dumps(base,protocol=4)); print("saved",flush=True)
if __name__=="__main__": main()
