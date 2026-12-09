import json,collections,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");ev=json.loads((R/"reports/zhihu_huimaqiang.json").read_text(encoding="utf-8"))
by=collections.defaultdict(list)
for e in ev: by[e['entry_date'][:4]].append(e['ret'])
for y,rs in sorted(by.items()):
 v=np.array(rs);print(y,len(v),round(float(v.mean()),2),round(float((v>0).mean()*100),1))
print('dates',min(e['entry_date'] for e in ev),max(e['entry_date'] for e in ev))
print('codes',collections.Counter(e['c'] for e in ev).most_common(10))
