# -*- coding: utf-8 -*-
"""历史 BiliMethod 日线近似。导入即读取本地日线并写同目录 bili_method_v1.json。
使用末日股票池和静态名称，不具备逐日资格证据。entry 字段为信号日，实际买价来自次日开盘。
末端强制退出，回撤曲线不含最后强制退出点。不可视作 P01 生产或严格时点回放。
"""
import pickle,re,json,numpy as np
from pathlib import Path
R=Path(r"E:/quant-dragon");OUT=R/"research/contest/bili_2026/strategy";m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes());names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
def arr(c,k):return np.array([(m[d].get(c) or {}).get(k) or np.nan for d in days],float)
def ma(x,n):
 o=np.full(len(x),np.nan)
 for i in range(n-1,len(x)):
  if np.isfinite(x[i-n+1:i+1]).all():o[i]=x[i-n+1:i+1].mean()
 return o
ic=np.array([(idx.get(d) or {}).get("close") or np.nan for d in days]);im7=ma(ic,7)
ipct=np.full(len(days),np.nan)
for i in range(1,len(days)):
 if np.isfinite(ic[i]) and np.isfinite(ic[i-1]) and ic[i-1]:ipct[i]=(ic[i]/ic[i-1]-1)*100
codes=[c for c in m[days[-1]] if re.fullmatch(r"\d{6}\.(SZ|SH)",str(c)) and not str(c).startswith(("688","689","300","301","302","8","4","920"))]
# data
D={}
for c in codes:
 D[c]={"o":arr(c,"open"),"c":arr(c,"close"),"p":arr(c,"pre_close"),"a":arr(c,"amount")}
for c in codes:
 for n in (5,10,20,60):D[c][f"m{n}"]=ma(D[c]["c"],n)
def bad(c):return "ST" in str(names.get(c,"")) or "退" in str(names.get(c,""))
cash=1.0;pos=None;eq=[];trades=[]
for i in range(60,len(days)-2):
 if pos and i>pos.get("entry_i",0):
  c=pos["code"];px=D[c]["o"][i]
  hold=i-pos["entry_i"]
  exit_now=(np.isfinite(ic[i-1]) and np.isfinite(im7[i-1]) and ic[i-1]<im7[i-1]) or (np.isfinite(D[c]["c"][i-1]) and np.isfinite(D[c]["m10"][i-1]) and D[c]["c"][i-1]<D[c]["m10"][i-1]) or hold>=10
  if exit_now and np.isfinite(px) and px>0:
   r=px/pos["cost"]-1-0.0036908;cash=pos["cash"]*(1+r);trades.append({"code":c,"entry":pos["date"],"exit":days[i],"ret":round(r*100,2)});pos=None
 eq.append((days[i],pos["cash"]*D[pos["code"]]["c"][i]/pos["cost"] if pos else cash))
 if pos is None and np.isfinite(ic[i]) and np.isfinite(im7[i]) and ic[i]>im7[i] and (not np.isfinite(ipct[i]) or ipct[i]>-2):
  cand=[]
  for c in codes:
   if bad(c) or not all(np.isfinite(D[c][k][i]) for k in ("c","m5","m20","m60","a")) or i<20:continue
   if not(D[c]["c"][i]>D[c]["m5"][i]>D[c]["m20"][i]>D[c]["m60"][i]):continue
   if D[c]["c"][i]/D[c]["m20"][i]>1.10:continue
   if D[c]["a"][i]<1e5:continue
   mom=D[c]["c"][i]/D[c]["c"][i-20]-1
   cand.append((mom,c))
  cand.sort(reverse=True)
  for mom,c in cand[:5]:
   o=D[c]["o"][i+1];p=D[c]["p"][i+1]
   if not(np.isfinite(o) and np.isfinite(p) and p>0):continue
   if o/p-1>=0.095:continue
   pos={"code":c,"date":days[i],"cost":o,"cash":cash,"entry_i":i+1};break
# force exit
if pos:
 c=pos["code"];px=D[c]["o"][-1]
 if np.isfinite(px):r=px/pos["cost"]-1-0.0036908;cash=pos["cash"]*(1+r);trades.append({"code":c,"entry":pos["date"],"exit":days[-1],"ret":round(r*100,2)})
eqa=np.array([x[1] for x in eq],float)
for i in range(1,len(eqa)):
 if not np.isfinite(eqa[i]):eqa[i]=eqa[i-1]
peak=np.maximum.accumulate(eqa);mdd=float((eqa/peak-1).min());cum=float(eqa[-1]-1);rets=np.array([t["ret"] for t in trades])
out={"trades":trades,"n":len(trades),"win":round(float((rets>0).mean()*100),1),"mean":round(float(rets.mean()),2),"cum":round(cum*100,2),"mdd":round(mdd*100,2),"start":eq[0][0],"end":eq[-1][0]}
(OUT/"bili_method_v1.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print(out["n"],out["win"],out["mean"],out["cum"],out["mdd"],out["start"],out["end"])