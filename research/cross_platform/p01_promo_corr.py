import json,pickle,numpy as np
from pathlib import Path
import scipy.stats as ss
R=Path(r"E:/quant-dragon");rows=json.loads((R/"reports/p01_orthogonal_scan.json").read_text(encoding="utf-8"))["rows"]
sent={str(k):v for k,v in pickle.loads((R/"data/sentiment/series.pkl").read_bytes()).items()}
lim=pickle.loads((R/"data/limit/limit_list.pkl").read_bytes())
xs=[];ys=[];zs=[];ws=[]
for r in rows:
 s=sent.get(r["d"]);l=len([x for x in (lim.get(r["d"]) or []) if x.get("limit")=="U"]);p=r.get("promo")
 if s is None or p is None or not np.isfinite(p): continue
 xs.append(p);ys.append(float(s));zs.append(l);ws.append(r["ret"])
print("n",len(xs))
print("promo~sent",ss.spearmanr(xs,ys))
print("promo~limit",ss.spearmanr(xs,zs))
print("promo~ret",ss.spearmanr(xs,ws))
print("sent~limit",ss.spearmanr(ys,zs))
