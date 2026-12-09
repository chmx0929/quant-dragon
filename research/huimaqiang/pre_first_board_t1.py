import json,pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); rows=json.loads((R/"reports/pre_first_board.json").read_text(encoding="utf-8")); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
rets=[]; hit=0
for x in rows:
 c=x['c']; i=di[x['date']]+1; j=i+1
 if j>=len(days): continue
 q=m[days[j]].get(c); o=(q or {}).get('open') or np.nan
 entry=x['entry']
 if not np.isfinite(o) or o<=0: continue
 rets.append(o/entry*(1-0.0036908)*100-100)
 if x['hit']: hit+=1
v=np.array(rets); print('n',len(v),'hits',hit,'mean',round(float(v.mean()),3),'median',round(float(np.median(v)),3),'win',round(float((v>0).mean()*100),1))
