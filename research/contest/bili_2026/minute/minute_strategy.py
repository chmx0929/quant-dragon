# -*- coding: utf-8 -*-
"""停用的 BiliMethod 分钟试验，仅保留旧结果的生成依据。导入即回放并改写同目录 JSON。
用当日终盘筛选 14:50 候选，直接按文件行序取价，还混用分钟原价与复权日价。
不能用于评估胜率或构建买点，详见上级目录 MINUTE_TEST_RESULT.md。与盘中主题 V7 无关。
"""
import pickle,re,json,numpy as np,pandas as pd
from pathlib import Path
R=Path(r"E:/quant-dragon");OUT=R/"research/contest/bili_2026/minute";m=pickle.loads((R/"data/backtest/cache/marketx_live.pkl").read_bytes());days=sorted(m);idx=pickle.loads((R/"data/index/sse_daily.pkl").read_bytes());names=pickle.loads((R/"data/live/stock_names.pkl").read_bytes())
def arr(c,k):return np.array([(m[d].get(c) or {}).get(k) or np.nan for d in days],float)
def ma(x,n):
 o=np.full(len(x),np.nan)
 for i in range(n-1,len(x)):
  if np.isfinite(x[i-n+1:i+1]).all():o[i]=x[i-n+1:i+1].mean()
 return o
ic=np.array([(idx.get(d) or {}).get("close") or np.nan for d in days]);im7=ma(ic,7)
codes=[c for c in m[days[-1]] if re.fullmatch(r"\d{6}\.(SZ|SH)",str(c)) and not str(c).startswith(("688","689","300","301","302","8","4","920"))]
D={}
for c in codes:
 D[c]={"c":arr(c,"close"),"o":arr(c,"open"),"a":arr(c,"amount")}
for c in codes:
 for n in (5,10,20,60):D[c][f"m{n}"]=ma(D[c]["c"],n)
cands={};signals={}
for i in range(60,len(days)-2):
 if not(np.isfinite(ic[i]) and np.isfinite(im7[i]) and ic[i]>im7[i]):continue
 rows=[]
 for c in codes:
  if "ST" in str(names.get(c,"")) or "退" in str(names.get(c,"")):continue
  if not all(np.isfinite(D[c][k][i]) for k in ("c","m5","m20","m60","a")):continue
  if not(D[c]["c"][i]>D[c]["m5"][i]>D[c]["m20"][i]>D[c]["m60"][i]):continue
  if D[c]["c"][i]/D[c]["m20"][i]>1.10:continue
  if D[c]["a"][i]<1e5:continue
  mom=D[c]["c"][i]/D[c]["c"][i-20]-1 if np.isfinite(D[c]["c"][i-20]) else -9
  rows.append((mom,c))
 rows.sort(reverse=True)
 for r,c in rows[:5]:
  signals.setdefault(c,[]).append(days[i])
# minute features
feat={}
for n,c in enumerate(signals,1):
 f=Path(R/"data/minute/by_stock")/(c.replace(".","_")+".parquet")
 if not f.exists():continue
 try:df=pd.read_parquet(f,columns=["trade_time","close","vol","amount"])
 except:continue
 df=df[df.trade_time.astype(str).str[-8:]<=("14:50:00")]
 df["date"]=df.trade_time.astype(str).str[:10].str.replace("-","")
 g=df.groupby("date")
 want=set(signals[c])
 for d,grp in g:
  if d not in want:continue
  p1450=float(grp["close"].iloc[-1]);vol=grp["vol"].sum();amt=grp["amount"].sum();vwap=amt/vol if vol else np.nan
  # 旧文件未排序。此处只输出特征 tail30，后续入场逻辑未使用。
  tail=float(grp["close"].iloc[-1]/grp["close"].iloc[-31]-1) if len(grp)>31 else np.nan
  feat[(c,d)]={"p1450":p1450,"vwap":vwap,"tail30":tail}
 if n%200==0:print("minute",n,"/",len(signals),flush=True)
(OUT/"minute_features.json").write_text(json.dumps({f"{c}|{d}":v for (c,d),v in feat.items()},ensure_ascii=False),encoding="utf-8")
# next_open 用后续开盘价，next_close 用后续存在特征的 p1450，未必是次日。
def sim(mode):
 cash=1.0;pos=None;trades=[];eq=[(days[60],1.0)]
 for i in range(60,len(days)-2):
  if pos:
   c=pos["code"];fe=feat.get((c,days[i]))
   if mode=="next_close":px=fe["p1450"] if fe else np.nan
   else:px=D[c]["o"][i]
   if np.isfinite(px) and px>0:
    r=px/pos["px"]-1-0.0036908;cash*=1+r;trades.append({"code":c,"entry":pos["date"],"exit":days[i],"ret":round(r*100,2)});pos=None
  if pos is None:
   # candidates for i, choose first valid top by mom
   cs=[]
   for c in signals:
    if days[i] in signals[c]:
     fe=feat.get((c,days[i]))
     if not fe:continue
     if not(np.isfinite(fe["vwap"]) and fe["p1450"]>fe["vwap"]):continue
     if fe["p1450"]/D[c]["o"][i]-1 >=0.095 if D[c]["o"][i] else False:continue
     cs.append((D[c]["c"][i]/D[c]["c"][i-20],c,fe))
   # 按含当日收盘价的 20 日动量降序。p1450 高于均价只用于筛选。
   cs.sort(key=lambda x:-x[0])
   if cs:
    mom,c,fe=cs[0];pos={"code":c,"date":days[i],"px":fe["p1450"]}
  # equity mark
  if pos:
   px=feat.get((pos["code"],days[i]),{}).get("p1450",D[pos["code"]]["c"][i])
   eq.append((days[i],cash*px/pos["px"]))
  else:eq.append((days[i],cash))
 eqa=np.array([x[1] for x in eq],float);peak=np.maximum.accumulate(eqa);mdd=float((eqa/peak-1).min())
 return {"n":len(trades),"win":round(float(np.mean([t["ret"]>0 for t in trades])*100),1) if trades else 0,"mean":round(float(np.mean([t["ret"] for t in trades])),2) if trades else 0,"cum":round(float(eqa[-1]-1)*100,2),"mdd":round(mdd*100,2),"trades":trades}
out={"next_open":sim("next_open"),"next_close":sim("next_close")}
(OUT/"minute_strategy.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
print({k:(v["n"],v["win"],v["mean"],v["cum"],v["mdd"]) for k,v in out.items()},flush=True)