import json,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");d=json.loads((R/"reports/p01_orthogonal_scan.json").read_text(encoding="utf-8"));rows=d["rows"]
def st(rs):
 v=np.array([x["ret"] for x in rs]);eq=1.0;peak=1.0;mdd=0
 for x in rs:
  eq*=1+x["ret"]/100;peak=max(peak,eq);mdd=min(mdd,eq/peak-1)
 return dict(n=len(v),mean=round(float(v.mean()),2),median=round(float(np.median(v)),2),win=round(float((v>0).mean()*100),1),net=round((eq-1)*100,1),mdd=round(mdd*100,1))
for y in ["2022","2023","2024","2025","2026"]:
 base=[x for x in rows if x["d"][:4]==y]
 f=[x for x in rows if x["d"][:4]==y and (not np.isfinite(x["promo"]) or x["promo"]>=0.10)]
 print(y,"base",st(base),"filter",st(f))
# spearman
import scipy.stats as ss
xs=[x["promo"] for x in rows if np.isfinite(x["promo"])];ys=[x["ret"] for x in rows if np.isfinite(x["promo"])]
print("spearman",ss.spearmanr(xs,ys))
# bootstrap difference high/low
lo=[x["ret"] for x in rows if np.isfinite(x["promo"]) and x["promo"]<0.10];hi=[x["ret"] for x in rows if np.isfinite(x["promo"]) and x["promo"]>=0.10]
print("hi",len(hi),np.mean(hi),"lo",len(lo),np.mean(lo))
rng=np.random.default_rng(1);diffs=[]
for _ in range(5000):
 diffs.append(rng.choice(hi,len(hi)).mean()-rng.choice(lo,len(lo)).mean())
print("bootstrap diff 95%",np.percentile(diffs,[2.5,97.5]),"p>0",np.mean(np.array(diffs)<=0))
