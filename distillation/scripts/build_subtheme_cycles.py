# -*- coding: utf-8 -*-
"""更细一层题材图：华为链/AI大模型/算力细分（19个）。
同群弹性角色为主；概念仅作归类；每个概念用全部同群弹性票波段（不要求Top3）；
高波动篮子最多20只；250日窗口高低区间；代表弹性票（最多/最少）同规则（市值<=800亿；同次数取波动率更大）。
"""
from __future__ import annotations
import gzip,json,collections,pickle
from pathlib import Path
import numpy as np,pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from scipy.signal import find_peaks
from matplotlib.backends.backend_pdf import PdfPages
R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/subtheme_cycles";(OUT/"charts").mkdir(parents=True,exist_ok=True)
for f in (OUT/"charts").glob("*.png"):f.unlink()
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
CM=collections.defaultdict(set);CN={}
for k,v in BOARDS.items():
 if v.get("type")!="concept":continue
 CN[v["name"]]=len(v.get("members") or [])
 for m in v.get("members") or []:CM[v["name"]].add(m["code"])
THEMES=["华为昇腾","华为鲲鹏","华为欧拉","华为海思概念股","华为盘古","华为数字能源","华为手机","鸿蒙概念","DeepSeek概念","智谱AI","多模态AI","AI语料","AI PC","AI手机","AI视频","AI眼镜","英伟达概念","AIGC概念","数据中心(AIDC)"]
MASTER=pickle.loads((R/"data/alt/v7_security_master.pkl").read_bytes());NAMES=MASTER.get("names") or {}
def nm(c):
 for a,b,n in NAMES.get(c,()):
  if a<="20261215" and (not b or "20261215"<=b):return n
 return c
def ok_name(c):
 n=nm(c);return not any(k in n for k in ("ST","退"))
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)};CPOS={c:i for i,c in enumerate(CODES)};PCT=Z["pct_chg"]
DATES=[d for d in DAYS if "20230101"<=d<="20261214"];BASE="20221230";ALLD=[d for d in DAYS if BASE<=d<="20261214"];IDX=[POS[d] for d in DATES]
CTX=json.loads((R/"distillation/analysis/context_daily.json").read_text(encoding="utf-8"));SSEB=CTX[BASE]["close"]
SSE=pd.Series({pd.Timestamp(d):CTX[d]["close"]/SSEB*100 for d in DATES if d in CTX})
mvraw=pickle.loads((R/"data/alt/basic_daily_20261214.pkl").read_bytes())["20261214"];MV={c:float(v.get("total_mv") or 0)/1e4 for c,v in mvraw.items()}
# elastic role holders per wave
wave_elastic=[];wave_days=collections.Counter()
for x in W:
 codes=[c for c,m in x["members"].items() if int(m)&4]
 wave_days[x["confirmed"]]+=1;wave_elastic.append((x["confirmed"],codes))
def vol(code):
 j=CPOS.get(code)
 if j is None:return 0.0
 return float(np.nanstd(PCT[IDX,j])*np.sqrt(242))
def index_basket(codes):
 cols=[CPOS[c] for c in codes];out=[]
 for d in ALLD:
  t=POS[d];row=PCT[t,cols];okm=np.isfinite(row);out.append(float(np.nanmean(row[okm]))/100 if okm.any() else 0.0)
 s=pd.Series(out,index=pd.to_datetime(ALLD));return 100.0*(1+s).cumprod()
def heat_series(days):
 hits=pd.Series(0.0,index=pd.to_datetime(DATES))
 for d in days:
  if d in set(DATES):hits.loc[pd.Timestamp(d)]=1
 tot=pd.Series([wave_days.get(d,0) for d in DATES],index=pd.to_datetime(DATES),dtype=float)
 return (hits.rolling(20,min_periods=5).sum()/tot.rolling(20,min_periods=5).sum()*100).replace([np.inf],np.nan)
def extrema(idx,dist=45,pf=0.08):
 s=idx.dropna();sm=s.rolling(10,center=True,min_periods=3).mean();rng=max(1e-6,float(sm.max()-sm.min()));prom=pf*rng
 pk,_=find_peaks(sm.values,distance=dist,prominence=prom);tr,_=find_peaks(-sm.values,distance=dist,prominence=prom)
 return [(s.index[i],float(s.iloc[i])) for i in pk],[(s.index[i],float(s.iloc[i])) for i in tr]
# first pass: strips
raw={}
for name in THEMES:
 members=CM.get(name,set());rc=collections.Counter();days=set()
 for day,codes in wave_elastic:
  for c in codes:
   if c in members and ok_name(c):rc[c]+=1;days.add(day)
 # basket top20 elastic by vol
 ranked=sorted(rc,key=lambda c:-vol(c))[:20]
 raw[name]=dict(members=members,ecodes=rc,days=days,basket=ranked)
# occurrence counts across new subtheme table (baskets)
occ=collections.Counter()
for name in THEMES:
 for c in raw[name]["basket"]:occ[c]+=1
# build index/range/tickets
rows=[]
for name in THEMES:
 members=raw[name]["members"];basket=raw[name]["basket"];tw=raw[name]["days"];ecodes=raw[name]["ecodes"]
 idx=index_basket(basket);idx=idx[idx.index>=pd.Timestamp("2023-01-03")];win=idx.iloc[-251:]
 hi=float(win.max());hidx=win.idxmax();lo=float(win.min());lidx=win.idxmin();cur=float(idx.iloc[-1]);pos=(cur-lo)/(hi-lo)*100 if hi>lo else 50.0
 hs=heat_series(tw);pks,trs=extrema(idx);top_pk=sorted(pks,key=lambda x:-x[1])[:2];top_tr=sorted(trs,key=lambda x:x[1])[:2]
 hpk,_=find_peaks(hs.fillna(0).rolling(5,center=True,min_periods=2).mean().values,distance=40,prominence=5);heat_pk=sorted([(hs.index[i],float(hs.iloc[i])) for i in hpk],key=lambda x:-x[1])[:2]
 cand=[]
 for c in basket:
  m=MV.get(c,0.0)
  if 0<m<=800:cand.append(dict(code=c,name=nm(c),occurrences=int(occ[c]),vol=round(vol(c),1),mv_yi=round(m,1)))
 pick=sorted(cand,key=lambda z:(-z["occurrences"],-z["vol"],z["code"]))[0] if cand else None
 least=sorted(cand,key=lambda z:(z["occurrences"],-z["vol"],z["code"]))[0] if cand else None
 rows.append(dict(name=name,ths_n=CN.get(name,0),elastic_n=len(ecodes),basket_n=len(basket),basket_vol=round(float(np.mean([vol(c) for c in basket])),1) if basket else 0,waves=len(tw),current=round(cur,1),high=round(hi,1),high_date=str(hidx.date()),low=round(lo,1),low_date=str(lidx.date()),position_pct=round(pos,2),distance_high_pct=round((cur/hi-1)*100,2),ret=round(float((idx.iloc[-1]/idx.iloc[0]-1)*100),1),maxdd=round(float((idx/idx.cummax()-1).min()*100),1),mdd_dt=str((idx/idx.cummax()-1).idxmin().date()),ticket=pick,least_ticket=least,idx=idx,hs=hs,top_pk=top_pk,top_tr=top_tr,heat_pk=heat_pk,q80=float(hs.quantile(.8)),q20=float(hs.quantile(.2))))
rows.sort(key=lambda x:-x["position_pct"])
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
def draw(r,pdf,path):
 idx=r["idx"];hs=r["hs"].reindex(idx.index).fillna(0);x=idx.index
 fig=plt.figure(figsize=(12,7.2),dpi=140);gs=fig.add_gridspec(2,1,height_ratios=[2.4,1.0],hspace=0.16,left=0.08,right=0.95,top=0.90,bottom=0.09)
 ax=fig.add_subplot(gs[0]);axh=fig.add_subplot(gs[1],sharex=ax)
 ax.plot(x,idx.values,color="#b03a2e",lw=1.8,label=f"同群弹性票等权（波动{r['basket_vol']:.0f}%）");ax.plot(x,idx.rolling(20,min_periods=5).mean().values,color="#e67e22",lw=0.9,label="20日均线")
 ss=SSE.reindex(x);ax.plot(x,ss.values,color="#7f8c8d",lw=1.0,ls="--",label="上证指数（参考，波动15%）")
 for i,(dt,v) in enumerate(r["top_pk"]):ax.scatter([dt],[v],color="#c0392b",s=24,zorder=5);ax.annotate(f"高 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,10),textcoords="offset points",ha="center",fontsize=7,color="#a93226",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 for i,(dt,v) in enumerate(r["top_tr"]):ax.scatter([dt],[v],color="#1e8449",s=24,zorder=5);ax.annotate(f"低 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,-16),textcoords="offset points",ha="center",fontsize=7,color="#196f3d",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 ax.set_ylabel("同群弹性票等权指数（2022-12-30=100）");ax.set_ylim(float(min(idx.min(),ss.min()))*0.94,float(max(idx.max(),ss.max()))*1.14);ax.grid(alpha=0.25);ax.legend(loc="upper left",frameon=False,fontsize=7.6)
 ax.set_title(f"{r['name']}（更细题材）：同花顺{r['ths_n']}只 → 同群弹性票{r['elastic_n']}只 → 高波动篮子{r['basket_n']}只｜波动{r['basket_vol']:.0f}%",fontsize=11.2,fontweight="bold",loc="left",pad=10)
 axh.plot(hs.index,hs.values,color="#8e44ad",lw=1.4,label="同群弹性票热度：20日同群波段占比（%）");axh.fill_between(hs.index,0,hs.values,color="#8e44ad",alpha=0.10);axh.axhline(r["q80"],color="#c0392b",ls=":",lw=0.8);axh.axhline(r["q20"],color="#2980b9",ls=":",lw=0.8)
 for dt,v in r["heat_pk"]:axh.scatter([dt],[v],color="#c0392b",s=18,zorder=5);axh.annotate(f"{dt.date()} {v:.0f}%",(dt,v),xytext=(0,5),textcoords="offset points",ha="center",fontsize=6.8,color="#7b241c")
 axh.set_ylabel("同群热度（%）");axh.grid(alpha=0.25);axh.legend(loc="upper left",frameon=False,fontsize=7.5)
 for a in (ax,axh):
  a.xaxis.set_major_locator(mdates.MonthLocator(interval=6));a.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
  for sp in ("top","right"):a.spines[sp].set_visible(False)
 ax.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
 fig.text(0.08,0.025,"更细题材：THS细概念仅作归类；同群弹性角色(mask&4)全波段；篮子为高波动前20只（已剔除当前ST/退市）；事后筛选，研究用。",fontsize=6.9,color="#555")
 fig.savefig(path,bbox_inches="tight",facecolor="white");pdf.savefig(fig,bbox_inches="tight",facecolor="white");plt.close(fig)
SLUG={"华为昇腾":"huawei_ascend","华为鲲鹏":"huawei_kunpeng","华为欧拉":"huawei_openEuler","华为海思概念股":"huawei_hisilicon","华为盘古":"huawei_pangu","华为数字能源":"huawei_digital_energy","华为手机":"huawei_phone","鸿蒙概念":"harmony","DeepSeek概念":"deepseek","智谱AI":"zhipu_ai","多模态AI":"multimodal_ai","AI语料":"ai_corpus","AI PC":"ai_pc","AI手机":"ai_phone","AI视频":"ai_video","AI眼镜":"ai_glasses","英伟达概念":"nvidia","AIGC概念":"aigc","数据中心(AIDC)":"aidc"}
pdf=PdfPages(OUT/"subtheme_cycles_2023_2026.pdf")
for r in rows:draw(r,pdf,OUT/"charts"/(SLUG.get(r["name"],"s")+".png"))
pdf.close()
js=[]
for r in rows:
 js.append({k:r[k] for k in ["name","ths_n","elastic_n","basket_n","basket_vol","waves","current","high","high_date","low","low_date","position_pct","distance_high_pct","ret","maxdd","mdd_dt","ticket","least_ticket"]})
js.append({"note":"ticket occurrences counted within 19 new subthemes only; index/basket top20 elastic; cap<=800; ties higher vol"})
(OUT/"subtheme_position_tickets.json").write_text(json.dumps(js[:-1],ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 更细题材（华为链/AI/算力）250日区间位置与代表弹性票","","同群弹性角色为主；THS细概念仅作归类；每个概念使用全部同群弹性票波段；篮子最多20只高波动弹性票（剔除ST/退市）；250日窗口 i-250..i；区间位置=(当前-低)/(高-低)。","","- PDF：subtheme_cycles_2023_2026.pdf；单图在 charts/；数据：subtheme_position_tickets.json","- 代表弹性票：市值<=800亿；表内出现次数最多/最少；同次数取波动率更大；出现次数只在19个更细题材之间统计。","","| 细概念 | 同花顺成员 | 同群弹性票 | 篮子波动 | 当前 | 250日高 | 250日低 | 区间位置 | 代表最多 | 出现最少 | 图 |","|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|"]
for r in rows:
 t=r["ticket"] or {};w=r["least_ticket"] or {}
 lines.append(f"| {r['name']} | {r['ths_n']} | {r['elastic_n']} | {r['basket_vol']:.0f}% | {r['current']:.1f} | {r['high']:.1f} | {r['low']:.1f} | {r['position_pct']:.2f}% | {t.get('name','—')}({t.get('code','—')})×{t.get('occurrences','—')} | {w.get('name','—')}({w.get('code','—')})×{w.get('occurrences','—')} | charts/{SLUG.get(r['name'],'s')}.png |")
(OUT/"README.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("n",len(rows))
for r in rows:print(r["name"],r["ths_n"],r["elastic_n"],r["basket_n"],r["basket_vol"],r["position_pct"],r["high_date"],r["low_date"],r["ticket"]["name"] if r["ticket"] else None,r["least_ticket"]["name"] if r["least_ticket"] else None)
