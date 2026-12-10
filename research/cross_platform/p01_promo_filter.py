# -*- coding: utf-8 -*-
"""首板晋级率作为P01买点市场门的近似组合测试（不替代全路径）。"""
import json,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");d=json.loads((R/"reports/p01_orthogonal_scan.json").read_text(encoding="utf-8"));rows=d["rows"]
def stats(rs):
 v=np.array([x["ret"] for x in rs]);eq=1.0;peak=1.0;mdd=0
 for x in rs:
  eq*=1+x["ret"]/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
 return {"n":len(v),"mean":round(float(v.mean()),2),"median":round(float(np.median(v)),2),"win":round(float((v>0).mean()*100),1),"net":round((eq-1)*100,1),"mdd":round(mdd*100,1)}
print("base",stats(rows))
for th in [0.10,0.12,0.15,0.18,0.20,0.22,0.25,0.30]:
 rs=[x for x in rows if not np.isfinite(x["promo"]) or x["promo"]>=th]
 s=stats(rs);print("promo>=",th,s)
# by year for best
for th in [0.15,0.20]:
 print("YEAR promo>=",th)
 for y in ["2022","2023","2024","2025","2026"]:
  rs=[x for x in rows if x["d"][:4]==y and (not np.isfinite(x["promo"]) or x["promo"]>=th)]
  print(y,stats(rs))
