import json,pickle,re,datetime,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); d=json.loads((R/"artifacts/bili_up_3546929266952873_videos.json").read_text(encoding="utf-8")); idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes()); days=sorted(idx); di={x:i for i,x in enumerate(days)}
def o2c(ds,n=1):
 cand=[x for x in days if x<=ds]
 if not cand: return None
 s=cand[-1]; i=di[s]+1
 if i+n-1>=len(days): return None
 return (idx[days[i+n-1]]['close']/idx[days[i]]['open']-1)*100
bear=['大跌','新低','退潮','冰点','腰斩','暴跌','下行','风险','缩量','砸盘','跳水','谨慎','休息','烂泥','待涨','亏钱','恐慌','破位','走弱','跌停','爆雷','利空','熊','资金流出','降温']
bull=['反弹','大涨','爆发','涨停潮','修复','机会','继续','强势','主升','好转','放量','上涨','回暖','拉升','反包','走强','涨停']
rows=[]
for v in d:
 ds=datetime.datetime.fromtimestamp(v['created'],datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d'); t=re.sub(r'<[^>]+>','',v['title']); b=sum(k in t for k in bear); u=sum(k in t for k in bull); lab='bear' if b>u else ('bull' if u>b else 'neutral'); rows.append((ds,lab,t,o2c(ds,1)))
def st(v):
 v=np.array([x for x in v if x is not None],float); return {'n':len(v),'mean':round(float(v.mean()),2),'median':round(float(np.median(v)),2),'win':round(float((v>0).mean()*100),1)}
print('all',st([r[3] for r in rows]))
for lab in ['bear','bull','neutral']:
 rs=[r for r in rows if r[1]==lab]; print(lab,st([r[3] for r in rs]))
for kw in ['反弹','新低','退潮','分歧','冰点','缩量','涨停潮']:
 rs=[r for r in rows if kw in r[2]]; print(kw,st([r[3] for r in rs]))
