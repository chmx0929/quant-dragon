# -*- coding: utf-8 -*-
"""旧版 P01 156 笔冻结研究按买入日集合竞价分组，ret 为毛收益。
固定已有交易做归因，没有重选股票或重跑单仓路径。导入即读取本地缓存并统计。"""
import json,pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon")
base=json.loads((R/"reports/v7_base_latest.json").read_text(encoding="utf-8"))
auc=pickle.loads((R/"data/auction/auction_o.pkl").read_bytes()); m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes()); days=sorted(m); di={d:i for i,d in enumerate(days)}
rows=[]
for t in base['trades']:
 d=str(t['d']); c=t['c']; i=di[d]; prev=days[i-1]
 q=(auc.get(d) or {}).get(c) or {}; o=float(q.get('o') or 0); amt=float(q.get('amt') or 0); vol=float(q.get('vol') or 0)
 pc=(m[prev].get(c) or {}).get('close') or np.nan
 v5=np.nanmean([((m[days[i-k]].get(c) or {}).get('amount') or np.nan) for k in range(1,6)]) if i>=5 else np.nan
 gap=(o/pc-1)*100 if o>0 and np.isfinite(pc) else np.nan
 # auction amt maybe same unit as amount? ratio
 ar=amt/(v5*1000) if amt>0 and np.isfinite(v5) and v5>0 else np.nan
 rows.append(dict(d=d,c=c,ret=float(t.get('ret') or 0),gap=gap,ar=ar,amt=amt,vol=vol))
def st(rs):
 v=np.array([x['ret'] for x in rs],float); return {'n':len(v),'mean':round(float(v.mean()),2),'median':round(float(np.median(v)),2),'win':round(float((v>0).mean()*100),1)}
print('all',st(rows))
for lab,fn in [('gap<0',lambda r:r['gap']<0),('0-1',lambda r:0<=r['gap']<=1),('1-3',lambda r:1<r['gap']<=3),('3-5',lambda r:3<r['gap']<=5),('5-9.5',lambda r:5<r['gap']<9.5),('gap>=0',lambda r:r['gap']>=0)]:
 rs=[r for r in rows if np.isfinite(r['gap']) and fn(r)]; print(lab,st(rs))
print('quant gap',np.nanpercentile([r['gap'] for r in rows],[10,25,50,75,90]))
for lab,fn in [('ar<0.1',lambda r:r['ar']<0.1),('0.1-0.3',lambda r:0.1<=r['ar']<0.3),('0.3-1',lambda r:0.3<=r['ar']<1),('>=1',lambda r:r['ar']>=1)]:
 rs=[r for r in rows if np.isfinite(r['ar']) and fn(r)]; print(lab,st(rs))
