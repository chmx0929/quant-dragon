# -*- coding: utf-8 -*-
"""历史试验脚本。导入即启动多个回测并写 artifacts/p01_opt/，不用于生产选股。
仅包含排序和板块数量三种候选，依赖当前 as_command 生成的字符串。
固定截止 20261210，缓存与参数会变化，不能仅凭旧文件存在断言本轮运行成功。
"""
import sys,subprocess,json,time
from pathlib import Path
sys.path.insert(0,r"E:/quant-dragon")
import config.v7 as v7
R=Path(r"E:/quant-dragon");base=v7.as_command(str(R/"data/backtest/cache/marketx_live.pkl"),str(R/"artifacts/p01_opt/base.json"),"20261210")
variants={
 "C1_rank_sector":("--rank insec","--rank sector"),
 "C1_top_sector10":("--top-sector 0","--top-sector 10"),
 "C4_rank_gain":("--rank insec","--rank gain"),
}
for name,(a,b) in variants.items():
 out=str(R/f"artifacts/p01_opt/{name}.json")
 cmd=base.replace(a,b).replace(str(R/"artifacts/p01_opt/base.json"),out)
 t=time.time();r=subprocess.run(cmd,shell=True,cwd=str(R),capture_output=True,text=True,encoding="utf-8",errors="replace");print(name,"rc",r.returncode,"sec",round(time.time()-t,1),flush=True)
 p=Path(out)
 if p.exists():
  d=json.loads(p.read_text(encoding="utf-8"));print(name,{k:d.get(k) for k in ("n","win","cum","net_cum","mdd")},flush=True)
 else:print(name,"NOOUT",flush=True)
