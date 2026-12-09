import pickle,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes()); days=sorted(idx)
a=[];b=[]
for i,d in enumerate(days[:-1]):
 a.append((idx[days[i+1]]['close']/idx[days[i]]['close']-1)*100)
 b.append((idx[days[i+1]]['close']/idx[days[i+1]]['open']-1)*100)
for n,v in [('cc',a),('oc',b)]:
 v=np.array(v); print(n,len(v),round(float(v.mean()),3),round(float((v>0).mean()*100),1),round(float(np.median(v)),3))
# period 20251001+
sub=[(i,d) for i,d in enumerate(days[:-1]) if d>='20251001']
for n,fun in [('cc',lambda i:(idx[days[i+1]]['close']/idx[days[i]]['close']-1)*100),('oc',lambda i:(idx[days[i+1]]['close']/idx[days[i+1]]['open']-1)*100)]:
 v=np.array([fun(i) for i,d in sub]);print('period',n,len(v),round(float(v.mean()),3),round(float((v>0).mean()*100),1))
