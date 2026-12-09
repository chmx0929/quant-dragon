# -*- coding: utf-8 -*-
"""多UP字幕/标题 -> 每日共识 -> 次日指数 & P01交易增量初筛。"""
import json,pickle,re,datetime,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon"); ART=R/"artifacts"; SUB=ART/"up_batch_subs"
# 标题/字幕
meta={}
for f in (ART/"up_batch").glob("*.json"):
 d=json.loads(f.read_text(encoding="utf-8"))
 for v in d['videos']: meta[v['bvid']]={'up':d['name'],'mid':d['mid'],'title':v['title'],'created':v['created']}
bull=['反弹','大涨','爆发','涨停潮','修复','机会','继续','强势','主升','好转','放量','上涨','回暖','拉升','反包','走强','涨停','买','低吸']
bear=['大跌','新低','退潮','冰点','腰斩','暴跌','下行','风险','缩量','砸盘','跳水','谨慎','休息','烂泥','待涨','亏钱','恐慌','破位','走弱','跌停','爆雷','利空','熊','资金流出','降温','分歧','兑现']
themes={'华为昇腾':['华为','昇腾','算力','国产替代'],'机器人':['机器人'],'网络安全':['网络安全','量子'],'光模块':['光模块','光通信','cpo'],'半导体':['半导体','芯片','存储'],'ai短剧':['ai短剧','短剧','传媒'],'稀土':['稀土'],'创新药':['创新药','医药']}
idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes()); days=sorted(idx); di={d:i for i,d in enumerate(days)}
def next_oc(ds):
 cand=[d for d in days if d<=ds]
 if not cand: return None
 i=di[cand[-1]]+1
 if i>=len(days): return None
 return (idx[days[i]]['close']/idx[days[i]]['open']-1)*100
def next_cc(ds,n=1):
 cand=[d for d in days if d<=ds]
 if not cand: return None
 i=di[cand[-1]]; j=i+n
 if j>=len(days): return None
 return (idx[days[j]]['close']/idx[days[i]]['close']-1)*100
recs=[]
for f in SUB.glob("*.json"):
 try: d=json.loads(f.read_text(encoding="utf-8"))
 except: continue
 b=d.get('bvid'); m=meta.get(b)
 if not m: continue
 txt=(m['title'] or '')+' '+''.join(x.get('content','') for x in d.get('body') or [])
 bt=sum(k in (m['title'] or '') for k in bull); br=sum(k in (m['title'] or '') for k in bear)
 lab='bull' if bt>br else ('bear' if br>bt else 'neutral')
 stage=''
 for k in ['冰点','退潮','分歧','高潮','一致','修复']:
  if k in txt: stage=k; break
 th=[t for t,ks in themes.items() if any(k in txt for k in ks)]
 ds=datetime.datetime.fromtimestamp(m['created'],datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y%m%d')
 recs.append(dict(bvid=b,up=m['up'],mid=m['mid'],date=ds,title=m['title'],label=lab,stage=stage,themes=th,oc=next_oc(ds),cc1=next_cc(ds,1),cc3=next_cc(ds,3)))
print('records',len(recs),'dates',len({r["date"] for r in recs}))
# 按日聚合
by={}
for r in recs: by.setdefault(r['date'],[]).append(r)
drows=[]
for d,rs in by.items():
 n=len(rs); nb=sum(r['label']=='bull' for r in rs); nr=sum(r['label']=='bear' for r in rs); nn=n-nb-nr
 net=(nb-nr)/n
 drows.append(dict(date=d,n=n,bull=nb,bear=nr,neutral=nn,net=net,oc=next_oc(d),cc1=next_cc(d,1),cc3=next_cc(d,3),
  ice=any(r['stage']=='冰点' for r in rs),retreat=any(r['stage']=='退潮' for r in rs),div=any(r['stage']=='分歧' for r in rs),high=any(r['stage']=='高潮' for r in rs),
  themes={t:sum(t in r['themes'] for r in rs) for t in themes}))
drows.sort(key=lambda x:x['date'])
json.dump(drows,open(R/"reports/multi_up_sentiment.json",'w',encoding='utf-8'),ensure_ascii=False,indent=1)
def st(v):
 v=np.array([x for x in v if x is not None],float); return {'n':len(v),'mean':round(float(v.mean()),3),'median':round(float(np.median(v)),3),'win':round(float((v>0).mean()*100),1)}
print('all',st([x['oc'] for x in drows]))
for lab,fn in [('net>0.3',lambda x:x['net']>0.3),('net<-0.3',lambda x:x['net']<-0.3),('ice',lambda x:x['ice']),('retreat',lambda x:x['retreat']),('div',lambda x:x['div']),('high',lambda x:x['high']),('n>=3',lambda x:x['n']>=3)]:
 rs=[x for x in drows if fn(x)]; print(lab,len(rs),'oc',st([x['oc'] for x in rs]),'cc3',st([x['cc3'] for x in rs]))
# 按net分组
vals=sorted(x['net'] for x in drows); q=[vals[int(len(vals)*p)] for p in (.25,.5,.75)]
print('q',q)
for name,lo,hi in [('low',-9,q[0]),('midlow',q[0],q[1]),('midhigh',q[1],q[2]),('high',q[2],9)]:
 rs=[x for x in drows if lo<x['net']<=hi]; print(name,len(rs),st([x['oc'] for x in rs]))
# P01 156 交易按信号日共识
base=json.loads((R/"reports/v7_base_latest.json").read_text(encoding="utf-8")); mp={x['date']:x for x in drows}
rows=[]
for t in base['trades']:
 sig=days[di[str(t['d'])]-1]; r=mp.get(sig)
 if r: rows.append((r['net'],float(t['ret']),t.get('d')))
print('P01 overlap',len(rows))
for lab,fn in [('net>0.3',lambda n:n>0.3),('net<-0.3',lambda n:n<-0.3),('net>=0',lambda n:n>=0),('net<0',lambda n:n<0)]:
 rs=[x for x in rows if fn(x[0])]; print(lab,len(rs),st([x[1] for x in rs]))
