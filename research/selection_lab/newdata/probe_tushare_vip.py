#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe Tushare VIP endpoints, record permissions/schema."""
from __future__ import annotations
import json,sys,time
from pathlib import Path
ROOT=Path(r"E:/quant-dragon"); sys.path.insert(0,str(ROOT))
from datahub.rate_limit import get_pro
OUT=ROOT/"research/selection_lab/newdata/tushare_probe.json"
D="20261127"; CODE="000001.SZ"
tests=[
 ("stock_basic",dict(exchange="SSE",list_status="L")),
 ("trade_cal",dict(exchange="SSE",start_date="20261101",end_date="20261127")),
 ("daily",dict(trade_date=D)),
 ("daily_basic",dict(trade_date=D)),
 ("stk_limit",dict(trade_date=D)),
 ("moneyflow",dict(trade_date=D)),
 ("moneyflow_hsgt",dict(start_date="20261101",end_date=D)),
 ("hsgt_top10",dict(trade_date=D,market_type="1")),
 ("hk_hold",dict(trade_date=D)),
 ("top_list",dict(trade_date=D)),
 ("top_inst",dict(trade_date=D)),
 ("ggt_top10",dict(trade_date=D)),
 ("ggt_daily",dict(trade_date=D)),
 ("stk_factor",dict(ts_code=CODE,start_date="20261101",end_date=D)),
 ("cyq_perf",dict(ts_code=CODE,start_date="20261101",end_date=D)),
 ("cyq_chips",dict(ts_code=CODE,trade_date=D)),
 ("stk_holdernumber",dict(ts_code=CODE,start_date="20240101",end_date=D)),
 ("stk_holdertrade",dict(ts_code=CODE,start_date="20240101",end_date=D)),
 ("stk_managers",dict(ts_code=CODE)),
 ("share_float",dict(ts_code=CODE,start_date="20240101",end_date=D)),
 ("block_trade",dict(trade_date=D)),
 ("margin",dict(trade_date=D)),
 ("margin_detail",dict(trade_date=D)),
 ("repurchase",dict(start_date="20260101",end_date=D)),
 ("stk_surv",dict(start_date="20260101",end_date=D)),
 ("stk_rewards",dict(ts_code=CODE)),
 ("stk_auction",dict(trade_date=D)),
 ("stk_auction_o",dict(trade_date=D)),
 ("stk_auction_c",dict(trade_date=D)),
 ("stk_premarket",dict(trade_date=D)),
 ("limit_list_d",dict(trade_date=D)),
 ("limit_list_ths",dict(trade_date=D)),
 ("limit_step",dict(trade_date=D)),
 ("kpl_list",dict(trade_date=D)),
 ("kpl_concept",dict(trade_date=D)),
 ("kpl_concept_cons",dict(trade_date=D)),
 ("ths_hot",dict(trade_date=D)),
 ("dc_hot",dict(trade_date=D)),
 ("moneyflow_ind_ths",dict(trade_date=D)),
 ("moneyflow_ind_dc",dict(trade_date=D)),
 ("moneyflow_mkt_dc",dict(trade_date=D)),
 ("moneyflow_cnt_ths",dict(trade_date=D)),
 ("moneyflow_dc",dict(trade_date=D)),
 ("ths_index",dict(exchange="A",type="N")),
 ("ths_member",dict(ts_code="885800.TI")),
 ("ths_daily",dict(trade_date=D)),
 ("dc_index",dict(trade_date=D)),
 ("dc_member",dict(trade_date=D)),
 ("dc_daily",dict(trade_date=D)),
 ("index_dailybasic",dict(trade_date=D)),
 ("index_member_all",dict(index_code="000300.SH")),
 ("index_global",dict(trade_date=D)),
 ("bak_basic",dict(trade_date=D)),
 ("stk_weekly_monthly",dict(ts_code=CODE,start_date="20261101",end_date=D,freq="W")),
 ("rt_k",dict(ts_code=CODE)),
 ("rt_tick",dict(ts_code=CODE)),
 ("stk_mins",dict(ts_code=CODE,freq="60min",start_date="2026-11-20 09:00:00",end_date="2026-11-27 15:00:00")),
 ("index_weight",dict(index_code="000300.SH",trade_date=D)),
 ("fund_share",dict(ts_code="510300.SH",trade_date=D)),
 ("fund_daily",dict(trade_date=D)),
]
def main():
 pro=get_pro(); out=[]
 for name,kw in tests:
  t=time.time()
  try:
   df=pro.query(name,**kw)
   rec={"api":name,"ok":True,"rows":int(len(df)),"cols":list(df.columns)[:30],"secs":round(time.time()-t,2)}
  except Exception as e:
   rec={"api":name,"ok":False,"err":f"{type(e).__name__}: {str(e)[:240]}","secs":round(time.time()-t,2)}
  out.append(rec); print(rec,flush=True)
 OUT.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
 ok=[x for x in out if x["ok"]]; print("OK",len(ok),"/",len(out))
if __name__=="__main__": main()
