#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build limit-up / KPL features."""
from __future__ import annotations
import pickle
from pathlib import Path
import pandas as pd,numpy as np
D=Path(r"E:/quant-dragon/research/selection_lab/newdata")
def main():
 lim=pd.concat(pickle.loads((D/"limit_list_d.pkl").read_bytes()),ignore_index=True)
 lim["trade_date"]=lim.trade_date.astype(str); lim["ts_code"]=lim.ts_code.astype(str)
 g=lim.groupby(["trade_date","ts_code"]).agg(lim_up=("limit",lambda s:(s=="U").sum()),lim_down=("limit",lambda s:(s=="D").sum()),lim_times=("limit_times","max"),lim_open=("open_times","max"),lim_pct=("pct_chg","max")).reset_index()
 kpl=pd.concat(pickle.loads((D/"kpl_list.pkl").read_bytes()),ignore_index=True)
 kpl["trade_date"]=kpl.trade_date.astype(str); kpl["ts_code"]=kpl.ts_code.astype(str)
 kg=kpl.groupby(["trade_date","ts_code"]).agg(kpl_flag=("ts_code","size"),kpl_status=("status","first"),kpl_net=("net_change","sum")).reset_index()
 out=g.merge(kg,on=["trade_date","ts_code"],how="outer")
 out.to_pickle(D/"limit_features.pkl"); print("rows",len(out),list(out.columns))
if __name__=="__main__": main()
