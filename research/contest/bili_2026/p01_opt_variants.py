# -*- coding: utf-8 -*-
import sys,subprocess,json,time
from pathlib import Path
sys.path.insert(0,r"E:/quant-dragon")
import config.v7 as v7
R=Path(r"E:/quant-dragon");base=v7.as_command(str(R/"data/backtest/cache/marketx_live.pkl"),str(R/"artifacts/p01_opt/base.json"),"20261210")
variants={
 "C3_market_gate_on":("--market-gate entry-off","--market-gate on"),
 "C1_rank_sector":("--rank insec","--rank sector"),
 "C1_top_sector10":("--top-sector 0","--top-sector 10"),
 "C2_min_sec_ret5_3":("--min-sec-ret5 -99.0","--min-sec-ret5 3.0"),
 "C4_rank_gain":("--rank insec","--rank gain"),
}
for name,(a,b) in variants.items():
 cmd=base.replace(a,b).replace("artifacts/p01_opt/base.json",f"artifacts/p01_opt/{name}.json")
 t=time.time();r=subprocess.run(cmd,shell=True,cwd=str(R),capture_output=True,text=True);print(name,"rc",r.returncode,"sec",round(time.time()-t,1),flush=True)
 p=R/f"artifacts/p01_opt/{name}.json"
 if p.exists():
  try:
   d=json.loads(p.read_text(encoding="utf-8"));print(name,{k:d.get(k) for k in ("n_trades","win_rate","total_return","max_drawdown","cagr")},flush=True)
  except Exception as e:print(name,"parse",e,flush=True)
 else:print(name,"NOOUT",r.stderr[-300:],flush=True)
