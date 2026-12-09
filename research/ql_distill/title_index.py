# -*- coding: utf-8 -*-
"""擒龙先生标题市场状态 -> 次日/3日上证指数收益初筛。"""
import json,pickle,re,datetime,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); d=json.loads((R/"artifacts/bili_up_3546929266952873_videos.json").read_text(encoding="utf-8"))
idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes()); days=sorted(idx); di={x:i for i,x in enumerate(days)}
C={x:idx[x]['close'] for x in days}; O={x:idx[x]['open'] for x in days}
def nxt_ret(ds,n=1):
 # ds video date; signal day=ds if trading else previous; entry next open? use close-to-close from signal close to n days later
 cand=[x for x in days if x<=ds]
 if not cand: return None
 s=cand[-1]; i=di[s]; j=i+n
 if j>=len(days): return None
 return (C[days[j]]/C[s]-1)*100
bear=['大跌','新低','退潮','冰点','腰斩','暴跌','下行','风险','缩量','砸盘','跳水','谨慎','休息','烂泥','待涨','亏钱','恐慌','破位','走弱','跌停','爆雷','利空','熊','资金流出','降温']
bull=['反弹','大涨','爆发','涨停潮','修复','机会','继续','强势','主升','好转','放量','上涨','回暖','拉升','反包','修复','走强','涨停']
stage=[]
rows=[]
for v in d:
 ds=datetime.datetime.fromtimestamp(v['created'],datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d')
 t=re.sub(r'<[^>]+>','',v.get('title') or '')
 b=sum(1 for k in bear if k in t); u=sum(1 for k in bull if k in t)
 lab='bear' if b>u else ('bull' if u>b else 'neutral')
 r1=nxt_ret(ds,1); r3=nxt_ret(ds,3)
 rows.append((ds,lab,b,u,r1,r3,t))
def st(vals):
 v=np.array([x for x in vals if x is not None],float)
 return {'n':len(v),'mean':round(float(v.mean()),2),'median':round(float(np.median(v)),2),'win':round(float((v>0).mean()*100),1)}
print('all',st([r[4] for r in rows]),st([r[5] for r in rows]))
for lab in ('bear','bull','neutral'):
 rs=[r for r in rows if r[1]==lab]
 print(lab,len(rs),'1d',st([r[4] for r in rs]),'3d',st([r[5] for r in rs]))
# 关键词冰点/退潮/分歧
for kw in ['冰点','退潮','分歧','涨停潮','反弹','新低','腰斩','缩量']:
 rs=[r for r in rows if kw in r[6]]; print(kw,len(rs),'1d',st([r[4] for r in rs]),'3d',st([r[5] for r in rs]))
# 按年份/基准
(R/"reports/ql_title_index.json").write_text(json.dumps({'all':len(rows),'rows':[{'date':r[0],'label':r[1],'r1':r[4],'r3':r[5],'title':r[6]} for r in rows]},ensure_ascii=False,indent=1),encoding='utf-8')
