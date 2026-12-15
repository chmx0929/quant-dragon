# -*- coding: utf-8 -*-
"""2023-2026 细概念弹性票图：只取同群弹性角色，再按波动率取高波动篮子；同花顺细概念仅作归类。
输出：distillation/analysis/elastic_theme_cycles/；只读研究，不改P01。
"""
from __future__ import annotations
import gzip,json,collections
from pathlib import Path
import numpy as np,pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from scipy.signal import find_peaks
from matplotlib.backends.backend_pdf import PdfPages

R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/elastic_theme_cycles";(OUT/"concepts").mkdir(parents=True,exist_ok=True)
for f in (OUT/"concepts").glob("*.png"):f.unlink()
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
MASTER=json.loads((R/"data/alt/v7_security_master.pkl").read_text(encoding="utf-8")) if False else None
try:
 import pickle
 MASTER=pickle.loads((R/"data/alt/v7_security_master.pkl").read_bytes());NAMES=MASTER.get("names") or {}
except Exception:
 NAMES={}
def nm(c):
 for a,b,n in NAMES.get(c,()):
  if a<="20261215" and (not b or "20261215"<=b):return n
 return c
con={};CM=collections.defaultdict(set)
for k,v in BOARDS.items():
 if v.get("type")!="concept":continue
 for m in v.get("members") or []:
  c=m["code"];con.setdefault(c,set()).add(v["name"]);CM[v["name"]].add(c)
BAD=("股通","融资融券","转融券","MSCI","富时","标普","预增","预亏","预盈","业绩","年报","中报","季报","送转","次新","ST","摘帽","破净","低价","大盘","中盘","小盘","重仓","QFII","社保","参股","创投","股权转让","举牌","回购","增持","员工持股","股权激励","定增","可转债","沪深300","中证","上证50","创业板","科创板","北交所","注册制","专精特新","国企改革","央企","一带一路","西部大开发","自贸区","证金持股","同花顺漂亮100","人民币贬值受益","海峡两岸","京津冀一体化","粤港澳大湾区","乡村振兴","同花顺中特估100","中字头股票","高股息精选","物业管理","期货概念")
def ok(n):return not any(b in n for b in BAD)
ALIAS={"CPO":"CPO","共封装光学(CPO)":"CPO","光通信":"光通信","光纤概念":"光通信","AIGC概念":"AIGC","文化传媒概念":"文化传媒","短剧游戏":"短剧游戏","虚拟现实":"虚拟现实","抖音概念(字节概念)":"抖音/字节","IP经济(谷子经济)":"IP经济","小金属概念":"小金属","金属铜":"铜","黄金概念":"黄金","智能电网":"智能电网","特高压":"特高压","可控核聚变":"可控核聚变","煤化工概念":"煤化工","煤炭概念":"煤炭","创新药":"创新药","医药电商":"医药电商","仿制药一致性评价":"仿制药","流感":"流感","肝炎概念":"肝炎","PCB概念":"PCB","液冷服务器":"液冷服务器","先进封装":"先进封装","存储芯片":"存储芯片","第三代半导体":"第三代半导体","特斯拉概念":"特斯拉","减速器":"减速器","华为汽车":"华为汽车","智能座舱":"智能座舱","毫米波雷达":"毫米波雷达","6G概念":"6G","鸿蒙概念":"鸿蒙","区块链":"区块链","网络安全":"网络安全","智慧政务":"智慧政务","数据安全":"数据安全","量子科技":"量子科技","卫星导航":"卫星导航","商业航天":"商业航天","军工信息化":"军工信息化","海工装备":"海工装备","超超临界发电":"超超临界发电","抽水蓄能":"抽水蓄能","碳中和":"碳中和"}
def can(n):return ALIAS.get(n,n)
for code,names in con.items():
 for n in names:CM[can(n)].add(code)
FINE={n for n,codes in CM.items() if 0<len(codes)<=600 and ok(n)}
# elastic role waves and top3 fine concepts by elastic counts
wave_elastic=[]
for x in W:
 codes=[c for c,m in x["members"].items() if int(m)&4]
 cc=collections.Counter()
 for c in codes:
  for n in con.get(c,()):
   nn=can(n)
   if ok(n) and nn in FINE:cc[nn]+=1
 wave_elastic.append((x["confirmed"],codes,set(n for n,_ in cc.most_common(3))))
mh=collections.defaultdict(collections.Counter);tot=collections.Counter();wave_days=collections.Counter()
for day,codes,ct in wave_elastic:
 wave_days[day]+=1
 for n in ct:mh[day[:6]][n]+=1;tot[n]+=1
con_union=collections.Counter()
for mo in sorted(mh):
 for n,v in mh[mo].most_common(3):con_union[n]+=1
themes=list(con_union.keys())
for n,_ in tot.most_common(25):
 if n not in themes:themes.append(n)
for n in ["人形机器人","减速器","传感器","机器视觉","PEEK材料","工业母机","CPO","光通信","液冷服务器","PCB","存储芯片","先进封装","第三代半导体","算力租赁","固态电池","钠离子电池","稀土永磁","黄金","卫星导航","商业航天","低空经济","可控核聚变","脑机接口","减肥药","CRO概念","短剧游戏","IP经济","海工装备","军工信息化"]:
 if n in FINE and n not in themes:themes.append(n)
set_w=collections.defaultdict(set)
for day,codes,ct in wave_elastic:
 for n in ct:
  if n in themes:set_w[n].add(day)
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)};CPOS={c:i for i,c in enumerate(CODES)};PCT=Z["pct_chg"]
DATES=[d for d in DAYS if "20230101"<=d<="20261214"];BASE="20221230";ALLD=[d for d in DAYS if BASE<=d<="20261214"];IDX=[POS[d] for d in DATES]
CTX=json.loads((R/"distillation/analysis/context_daily.json").read_text(encoding="utf-8"));SSE_BASE=CTX[BASE]["close"]
def sse_series():
 return pd.Series({pd.Timestamp(d):CTX[d]["close"]/SSE_BASE*100 for d in DATES if d in CTX})
def vol_of(codes):
 cols=[CPOS[c] for c in codes if c in CPOS]
 if not cols:return 0.0
 return float(np.nanmean(np.nanstd(PCT[IDX][:,cols],axis=0)*np.sqrt(242)))
def index_basket(codes):
 cols=[CPOS[c] for c in codes];out=[]
 for d in ALLD:
  t=POS[d];row=PCT[t,cols];okm=np.isfinite(row);out.append(float(np.nanmean(row[okm]))/100 if okm.any() else 0.0)
 s=pd.Series(out,index=pd.to_datetime(ALLD));return 100.0*(1+s).cumprod()
def heat_series(days):
 hits=pd.Series(0.0,index=pd.to_datetime(DATES))
 for d in days:
  if d in set(DATES):hits.loc[pd.Timestamp(d)]=1
 totw=pd.Series([wave_days.get(d,0) for d in DATES],index=pd.to_datetime(DATES),dtype=float)
 return (hits.rolling(20,min_periods=5).sum()/totw.rolling(20,min_periods=5).sum()*100).replace([np.inf],np.nan)
def extrema(idx,dist=45,pf=0.08):
 s=idx.dropna();sm=s.rolling(10,center=True,min_periods=3).mean();rng=max(1e-6,float(sm.max()-sm.min()));prom=pf*rng
 pk,_=find_peaks(sm.values,distance=dist,prominence=prom);tr,_=find_peaks(-sm.values,distance=dist,prominence=prom)
 return [(s.index[i],float(s.iloc[i])) for i in pk],[(s.index[i],float(s.iloc[i])) for i in tr]
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
SSE=sse_series()
def build_theme(name):
 members=CM[name];tw=set_w[name];ecodes=set();rc=collections.Counter()
 for day,codes,ct in wave_elastic:
  if day not in tw:continue
  for c in codes:
   if c in members:rc[c]+=1;ecodes.add(c)
 # exclude current ST/delisted names (online P01 excludes ST/delisted; research note: hindsight filter)
 ecodes={c for c in ecodes if not any(k in nm(c) for k in ("ST","退"))}
 # top 20 by full-period realized vol (elastic role only)
 ranked=sorted(ecodes,key=lambda c:-vol_of([c]));basket=ranked[:20]
 idx=index_basket(basket);idx=idx[idx.index>=pd.Timestamp("2023-01-03")]
 hs=heat_series(tw);q80=float(hs.quantile(.8));q20=float(hs.quantile(.2))
 pks,trs=extrema(idx);top_pk=sorted(pks,key=lambda x:-x[1])[:2];top_tr=sorted(trs,key=lambda x:x[1])[:2]
 hpk,_=find_peaks(hs.fillna(0).rolling(5,center=True,min_periods=2).mean().values,distance=40,prominence=5);heat_pk=sorted([(hs.index[i],float(hs.iloc[i])) for i in hpk],key=lambda x:-x[1])[:2]
 dd=idx/idx.cummax()-1
 return dict(name=name,ths_n=len(members),elastic_n=len(ecodes),basket_n=len(basket),basket_codes=basket,basket_vol=round(vol_of(basket),1),waves=len(tw),idx=idx,heat=hs,top_pk=top_pk,top_tr=top_tr,heat_pk=heat_pk,q80=q80,q20=q20,ret=float((idx.iloc[-1]/idx.iloc[0]-1)*100),maxdd=float(dd.min()*100),mdd_dt=str(dd.idxmin().date()),hi=(str(idx.idxmax().date()),round(float(idx.max()),1)),lo=(str(idx.idxmin().date()),round(float(idx.min()),1)))
def draw(r,pdf,path):
 idx=r["idx"];hs=r["heat"].reindex(idx.index).fillna(0);x=idx.index
 fig=plt.figure(figsize=(12,7.2),dpi=140);gs=fig.add_gridspec(2,1,height_ratios=[2.4,1.0],hspace=0.16,left=0.08,right=0.95,top=0.90,bottom=0.09)
 ax=fig.add_subplot(gs[0]);axh=fig.add_subplot(gs[1],sharex=ax)
 ax.plot(x,idx.values,color="#b03a2e",lw=1.8,label=f"同群弹性票等权（波动{r['basket_vol']:.0f}%）")
 ax.plot(x,idx.rolling(20,min_periods=5).mean().values,color="#e67e22",lw=0.9,label="20日均线")
 ss=SSE.reindex(x);ax.plot(x,ss.values,color="#7f8c8d",lw=1.0,ls="--",label="上证指数（参考，波动15%）")
 for i,(dt,v) in enumerate(r["top_pk"]):ax.scatter([dt],[v],color="#c0392b",s=24,zorder=5);ax.annotate(f"高 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,10),textcoords="offset points",ha="center",fontsize=7,color="#a93226",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 for i,(dt,v) in enumerate(r["top_tr"]):ax.scatter([dt],[v],color="#1e8449",s=24,zorder=5);ax.annotate(f"低 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,-16),textcoords="offset points",ha="center",fontsize=7,color="#196f3d",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 ax.set_ylabel("同群弹性票等权指数（2022-12-30=100）");ax.set_ylim(float(min(idx.min(),ss.min()))*0.94,float(max(idx.max(),ss.max()))*1.14);ax.grid(alpha=0.25);ax.legend(loc="upper left",frameon=False,fontsize=7.6)
 ax.set_title(f"{r['name']}（细概念·弹性票）：THS{r['ths_n']}只 → 同群弹性票{r['elastic_n']}只 → 高波动篮子{r['basket_n']}只｜波动{r['basket_vol']:.0f}%",fontsize=11.5,fontweight="bold",loc="left",pad=10)
 axh.plot(hs.index,hs.values,color="#8e44ad",lw=1.4,label="同群弹性票热度：20日同群波段占比（%）");axh.fill_between(hs.index,0,hs.values,color="#8e44ad",alpha=0.10);axh.axhline(r["q80"],color="#c0392b",ls=":",lw=0.8);axh.axhline(r["q20"],color="#2980b9",ls=":",lw=0.8)
 for dt,v in r["heat_pk"]:axh.scatter([dt],[v],color="#c0392b",s=18,zorder=5);axh.annotate(f"{dt.date()} {v:.0f}%",(dt,v),xytext=(0,5),textcoords="offset points",ha="center",fontsize=6.8,color="#7b241c")
 axh.set_ylabel("同群热度（%）");axh.grid(alpha=0.25);axh.legend(loc="upper left",frameon=False,fontsize=7.5)
 for a in (ax,axh):
  a.xaxis.set_major_locator(mdates.MonthLocator(interval=6));a.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
  for sp in ("top","right"):a.spines[sp].set_visible(False)
 ax.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
 fig.text(0.08,0.025,"弹性票=同群波段内弹性角色(mask&4)；再按2023-2026年化波动率取前20只（不足全取）；细概念/行业仅作归类（THS 2026-12-02）；事后筛选，研究用。",fontsize=6.9,color="#555")
 fig.savefig(path,bbox_inches="tight",facecolor="white");pdf.savefig(fig,bbox_inches="tight",facecolor="white");plt.close(fig)
SLUG={"人形机器人":"humanoid_robot","减速器":"reducer","传感器":"sensor","机器视觉":"machine_vision","PEEK材料":"peek","工业母机":"machine_tool","CPO":"cpo","光通信":"optical_comm","液冷服务器":"liquid_cooling","PCB":"pcb","存储芯片":"storage_chip","先进封装":"advanced_packaging","第三代半导体":"gen3_semiconductor","算力租赁":"compute_leasing","固态电池":"solid_battery","钠离子电池":"sodium_battery","稀土永磁":"rare_earth","黄金":"gold","卫星导航":"satellite_nav","商业航天":"commercial_space","低空经济":"low_altitude","可控核聚变":"fusion","脑机接口":"bci","减肥药":"weight_loss_drug","CRO概念":"cro","短剧游戏":"short_drama","IP经济":"ip_economy","海工装备":"offshore_equipment","军工信息化":"military_info"}
res=[]
for n in sorted(themes,key=lambda x:(-con_union[x],-tot[x],x)):
 if not set_w.get(n):continue
 r=build_theme(n);r["path"]=f"concepts/{SLUG.get(n,'elastic_%02d'%len(res))}.png";res.append(r)
pdf=PdfPages(OUT/"elastic_theme_cycles_2023_2026.pdf")
for r in res:draw(r,pdf,OUT/r["path"])
pdf.close()
js=[]
for r in res:
 js.append(dict(name=r["name"],ths_n=r["ths_n"],elastic_n=r["elastic_n"],basket_n=r["basket_n"],basket_vol=r["basket_vol"],waves=r["waves"],path=r["path"],ret=round(r["ret"],1),maxdd=round(r["maxdd"],1),mdd_dt=r["mdd_dt"],hi=(r["hi"][0],r["hi"][1]),lo=(r["lo"][0],r["lo"][1]),peaks=[(str(d.date()),round(v,1)) for d,v in r["top_pk"]],troughs=[(str(d.date()),round(v,1)) for d,v in r["top_tr"]],heat_peaks=[(str(d.date()),round(v,1)) for d,v in r["heat_pk"]]))
(OUT/"elastic_theme_cycles.json").write_text(json.dumps(js,ensure_ascii=False,indent=1),encoding="utf-8")
# 250交易日窗口高点（i-250..i，与线上板块低点窗口同边界）
hd=[]
for r in res:
 idx=r["idx"];win=idx.iloc[-251:];hi=float(win.max());hdt=str(win.idxmax().date());cur=float(idx.iloc[-1]);dist=(cur/hi-1)*100
 hd.append(dict(name=r["name"],current=round(cur,1),high=round(hi,1),high_date=hdt,distance_pct=round(dist,2),window_start=str(win.index[0].date()),window_end=str(win.index[-1].date()),window_n=len(win),basket_n=r["basket_n"],basket_vol=r["basket_vol"],path=r["path"]))
hd.sort(key=lambda x:-x["distance_pct"])
(OUT/"high_distance_250.json").write_text(json.dumps(hd,ensure_ascii=False,indent=1),encoding="utf-8")
# 区间位置：同窗口 i-250..i 低点=窗口累计收益首次最低（=收盘最低首次），高点=收盘最高
rp=[]
for r in res:
 idx=r["idx"];win=idx.iloc[-251:];hi=float(win.max());hidx=win.idxmax();lo=float(win.min());lidx=win.idxmin();cur=float(idx.iloc[-1]);pos=(cur-lo)/(hi-lo)*100 if hi>lo else 50.0
 tickets=[dict(code=c,name=nm(c)) for c in r["basket_codes"]]
 rp.append(dict(name=r["name"],current=round(cur,1),high=round(hi,1),high_date=str(hidx.date()),low=round(lo,1),low_date=str(lidx.date()),position_pct=round(pos,2),distance_high_pct=round((cur/hi-1)*100,2),basket_n=r["basket_n"],basket_vol=r["basket_vol"],window_start=str(win.index[0].date()),window_end=str(win.index[-1].date()),elastic_tickets=tickets))
rp.sort(key=lambda x:-x["position_pct"])
(OUT/"range_position_250.json").write_text(json.dumps(rp,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 2023-2026 细概念弹性票图（同群弹性角色为主，高波动篮子）","","只取同群波段中的弹性角色；再按2023-2026年化波动率取前20只（不足全取）；同花顺细概念仅作归类；上证指数仅作波动参考。","","- PDF：elastic_theme_cycles_2023_2026.pdf；单图在 concepts/；数据：elastic_theme_cycles.json","","| 细概念 | 同花顺成员 | 同群弹性票 | 高波动篮子 | 篮子波动 | 区间收益 | 区间高 | 区间低 | 图 |","|---|---:|---:|---:|---:|---:|---|---|---|"]
for r in js:lines.append(f"| {r['name']} | {r['ths_n']} | {r['elastic_n']} | {r['basket_n']} | {r['basket_vol']:.0f}% | {r['ret']:+.1f}% | {r['hi'][0]} {r['hi'][1]:.0f} | {r['lo'][0]} {r['lo'][1]:.0f} | [{r['path']}]({r['path']}) |")
(OUT/"README.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("themes",len(res))
for r in res[:15]:print(r["name"],r["ths_n"],r["elastic_n"],r["basket_n"],r["basket_vol"],round(r["ret"],1),r["path"])
