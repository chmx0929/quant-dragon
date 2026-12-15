# -*- coding: utf-8 -*-
"""2023-2026 同群主线主题（行业/概念）逐个画图：同群龙头+中军为主，THS概念仅作归类。
输出：distillation/analysis/theme_cycles/ 下 PNG/PDF/README/JSON；只读研究，不改P01。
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

R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/theme_cycles";OUT.mkdir(parents=True,exist_ok=True)
for d in ["concepts","sectors"]:(OUT/d).mkdir(exist_ok=True)
for d in ["concepts","sectors"]:
 for f in (OUT/d).glob("*.png"):f.unlink()
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
con={};sec={};CN={};SN={}
for k,v in BOARDS.items():
 t=v.get("type")
 for m in v.get("members") or []:
  c=m["code"]
  if t=="concept":con.setdefault(c,set()).add(v["name"])
  elif t=="sector":sec.setdefault(c,set()).add(v["name"])
 if t=="concept":CN[v["name"]]=len(v.get("members") or [])
 if t=="sector":SN[v["name"]]=len(v.get("members") or [])
BAD=("股通","融资融券","转融券","MSCI","富时","标普","预增","预亏","预盈","业绩","年报","中报","季报","送转","次新","ST","摘帽","破净","低价","大盘","中盘","小盘","重仓","QFII","社保","参股","创投","股权转让","举牌","回购","增持","员工持股","股权激励","定增","可转债","沪深300","中证","上证50","创业板","科创板","北交所","注册制","专精特新","国企改革","央企","一带一路","西部大开发","自贸区","证金持股","同花顺漂亮100")
def ok(n):return not any(b in n for b in BAD)
ALIAS={"CPO":"CPO/光模块","共封装光学(CPO)":"CPO/光模块","光通信":"CPO/光模块","光纤概念":"CPO/光模块","AIGC概念":"AIGC","文化传媒概念":"文化传媒","短剧游戏":"短剧/游戏","虚拟现实":"VR/虚拟现实","抖音概念(字节概念)":"抖音/字节","IP经济(谷子经济)":"IP经济","小金属概念":"小金属","金属铜":"铜","黄金概念":"黄金","智能电网":"智能电网","特高压":"特高压","可控核聚变":"可控核聚变","煤化工概念":"煤化工","煤炭概念":"煤炭","高股息精选":"高股息","创新药":"创新药","医药电商":"医药电商","仿制药一致性评价":"仿制药","流感":"流感","肝炎概念":"肝炎","PCB概念":"PCB","液冷服务器":"液冷/算力","先进封装":"先进封装","存储芯片":"存储芯片","第三代半导体":"第三代半导体","特斯拉概念":"特斯拉","减速器":"减速器","华为汽车":"华为汽车","智能座舱":"智能座舱","毫米波雷达":"毫米波雷达","6G概念":"6G","物业管理":"物业管理","鸿蒙概念":"鸿蒙","区块链":"区块链","网络安全":"网络安全","智慧政务":"智慧政务","数据安全":"数据安全","量子科技":"量子科技","卫星导航":"卫星导航","商业航天":"商业航天","军工":"军工","海工装备":"海工装备","超超临界发电":"超超临界发电","抽水蓄能":"抽水蓄能","碳中和":"碳中和"}
def can(n):return ALIAS.get(n,n)
CM=collections.defaultdict(set);SM=collections.defaultdict(set)
for code,names in con.items():
 for n in names:CM[can(n)].add(code)
for code,names in sec.items():
 for n in names:SM[n].add(code)
role_waves=[]
for x in W:
 codes=[c for c,m in x["members"].items() if int(m)&3]
 cc=collections.Counter();ss=collections.Counter()
 for c in codes:
  for n in con.get(c,()):
   if ok(n):cc[can(n)]+=1
  for n in sec.get(c,()):ss[n]+=1
 role_waves.append((x["confirmed"],codes,set(n for n,_ in cc.most_common(3)),set(n for n,_ in ss.most_common(3))))
mh=collections.defaultdict(collections.Counter);sh=collections.defaultdict(collections.Counter)
for day,codes,ct,st in role_waves:
 mo=day[:6]
 for n in ct:mh[mo][n]+=1
 for n in st:sh[mo][n]+=1
con_union=collections.Counter();sec_union=collections.Counter()
for mo in sorted(mh):
 for n,v in mh[mo].most_common(3):con_union[n]+=1
for mo in sorted(sh):
 for n,v in sh[mo].most_common(3):sec_union[n]+=1
sec_total=collections.Counter()
for day,codes,ct,st in role_waves:
 for n in st:sec_total[n]+=1
sec_themes=[n for n in sec_union if sec_union[n]>=2 or sec_total[n]>=25]
for n,_ in sec_total.most_common(12):
 if n not in sec_themes:sec_themes.append(n)
con_total=collections.Counter()
for day,codes,ct,st in role_waves:
 for n in ct:con_total[n]+=1
con_themes=list(con_union.keys())
for n,_ in con_total.most_common(20):
 if n not in con_themes:con_themes.append(n)
for n in ["商业航天","黄金","PCB","低空经济","固态电池","稀土永磁","智能电网","特高压","华为汽车","车联网(车路协同)","存储芯片","算力租赁"]:
 if n in CM and n not in con_themes:con_themes.append(n)
for n in ["贵金属","能源金属","军工装备","军工电子"]:
 if n in SM and n not in sec_themes:sec_themes.append(n)
set_con=collections.defaultdict(set);set_sec=collections.defaultdict(set)
for day,codes,ct,st in role_waves:
 for n in ct:
  if n in con_themes:set_con[n].add(day)
 for n in st:
  if n in sec_themes:set_sec[n].add(day)
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)};CPOS={c:i for i,c in enumerate(CODES)};PCT=Z["pct_chg"]
DATES=[d for d in DAYS if "20230101"<=d<="20261214"];BASE="20221230";ALLD=[d for d in DAYS if BASE<=d<="20261214"]
wave_days={d:0 for d in DATES}
for day,codes,ct,st in role_waves:
 if day in wave_days:wave_days[day]+=1
def index_basket(codes):
 cols=[CPOS.get(c) for c in codes];cols=[j for j in cols if j is not None]
 out=[]
 for d in ALLD:
  t=POS[d];row=PCT[t,cols];ok=np.isfinite(row);out.append(float(np.nanmean(row[ok]))/100 if ok.any() else 0.0)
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
 def rows(ii):return [(s.index[i],float(s.iloc[i])) for i in ii]
 return rows(pk),rows(tr)
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
SLUG={"机器人概念":"robot","人形机器人":"humanoid_robot","CPO/光模块":"cpo","PCB":"pcb","小金属":"small_metals","创新药":"innovative_drugs","商业航天":"commercial_space","人工智能":"ai","新能源汽车":"new_energy_vehicle","华为概念":"huawei","芯片概念":"chips","数据中心(AIDC)":"aidc","储能":"storage","军工":"defense","文化传媒":"media","汽车零部件":"auto_parts","半导体":"semiconductor","元件":"components","通信设备":"telecom_equipment","印制电路板":"pcb_sector","电力":"power","工业金属":"industrial_metals","零售":"retail","房地产":"real_estate","化学制药":"pharma","电网设备":"grid_equipment"}
def build_theme(name,kind):
 members=(CM if kind=="concept" else SM).get(name,set());tw=set_con.get(name,set()) if kind=="concept" else set_sec.get(name,set())
 rc=collections.Counter()
 for day,codes,ct,st in role_waves:
  if day not in tw:continue
  for c in codes:
   if c in members:rc[c]+=1
 rep={c for c,n in rc.items() if n>=2}
 basket=rep if len(rep)>=10 else set(rc)
 idx=index_basket(basket);idx=idx[idx.index>=pd.Timestamp("2023-01-03")]
 hs=heat_series(tw);q80=float(hs.quantile(.8));q20=float(hs.quantile(.2))
 pks,trs=extrema(idx);top_pk=sorted(pks,key=lambda x:-x[1])[:2];top_tr=sorted(trs,key=lambda x:x[1])[:2]
 hpk,_=find_peaks(hs.fillna(0).rolling(5,center=True,min_periods=2).mean().values,distance=40,prominence=5);heat_pk=sorted([(hs.index[i],float(hs.iloc[i])) for i in hpk],key=lambda x:-x[1])[:2]
 dd=idx/idx.cummax()-1;maxdd=float(dd.min()*100);mdd_dt=str(dd.idxmin().date())
 return dict(name=name,kind=kind,ths_n=len(members),basket_n=len(basket),waves=len(tw),idx=idx,heat=hs,top_pk=top_pk,top_tr=top_tr,heat_pk=heat_pk,q80=q80,q20=q20,ret=float((idx.iloc[-1]/idx.iloc[0]-1)*100),maxdd=maxdd,mdd_dt=mdd_dt,hi=(str(idx.idxmax().date()),round(float(idx.max()),1)),lo=(str(idx.idxmin().date()),round(float(idx.min()),1)))
def draw(r,pdf=None,path=None):
 name=r["name"];kind="概念" if r["kind"]=="concept" else "行业";idx=r["idx"];hs=r["heat"].reindex(idx.index).fillna(0)
 fig=plt.figure(figsize=(12,7.2),dpi=140);gs=fig.add_gridspec(2,1,height_ratios=[2.4,1.0],hspace=0.16,left=0.08,right=0.95,top=0.90,bottom=0.09)
 ax=fig.add_subplot(gs[0]);axh=fig.add_subplot(gs[1],sharex=ax);x=idx.index
 ax.plot(x,idx.values,color="#123b5d",lw=1.8,label="同群龙头+中军等权指数（2022-12-30=100）")
 ax.plot(x,idx.rolling(20,min_periods=5).mean().values,color="#e67e22",lw=1.0,label="20日均线")
 for i,(dt,v) in enumerate(r["top_pk"]):ax.scatter([dt],[v],color="#c0392b",s=24,zorder=5);ax.annotate(f"高 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,10),textcoords="offset points",ha="center",fontsize=7,color="#a93226",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 for i,(dt,v) in enumerate(r["top_tr"]):ax.scatter([dt],[v],color="#1e8449",s=24,zorder=5);ax.annotate(f"低 {dt.date()} {v:.0f}",(dt,v),xytext=(-22 if i==0 else 22,-16),textcoords="offset points",ha="center",fontsize=7,color="#196f3d",bbox=dict(facecolor="white",alpha=0.75,edgecolor="none",pad=1))
 ax.set_ylabel("同群篮子等权指数");ax.set_ylim(float(idx.min())*0.94,float(idx.max())*1.14);ax.grid(alpha=0.25);ax.legend(loc="upper left",frameon=False,fontsize=8)
 ax.set_title(f"{name}（{kind}）：同花顺{r['ths_n']}只 → 同群篮子{r['basket_n']}只｜2023-01至2026-12",fontsize=12.5,fontweight="bold",loc="left",pad=10)
 axh.plot(hs.index,hs.values,color="#8e44ad",lw=1.4,label="同群热度：20日同群波段占比（%）");axh.fill_between(hs.index,0,hs.values,color="#8e44ad",alpha=0.10)
 axh.axhline(r["q80"],color="#c0392b",ls=":",lw=0.8);axh.axhline(r["q20"],color="#2980b9",ls=":",lw=0.8)
 for dt,v in r["heat_pk"]:axh.scatter([dt],[v],color="#c0392b",s=18,zorder=5);axh.annotate(f"{dt.date()} {v:.0f}%",(dt,v),xytext=(0,5),textcoords="offset points",ha="center",fontsize=6.8,color="#7b241c")
 axh.set_ylabel("同群热度（%）");axh.grid(alpha=0.25);axh.legend(loc="upper left",frameon=False,fontsize=7.5)
 for a in (ax,axh):
  a.xaxis.set_major_locator(mdates.MonthLocator(interval=6));a.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
  for sp in ("top","right"):a.spines[sp].set_visible(False)
 ax.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
 fig.text(0.08,0.025,"同群：角色库波段，只取每轮龙头/中军；概念/行业仅用于归类（同花顺 2026-12-02 快照）；篮子为同群历史龙头/中军中出现≥2次者等权（不足10只取全部；事后成员，研究用）。",fontsize=7.2,color="#555")
 if path:fig.savefig(path,bbox_inches="tight",facecolor="white")
 if pdf is not None:pdf.savefig(fig,bbox_inches="tight",facecolor="white")
 plt.close(fig)
results=[]
for name in sorted(con_themes,key=lambda n:(-con_union[n],n)):
 r=build_theme(name,"concept");slug=SLUG.get(name,f"concept_{len(results)+1:02d}");r["path"]=f"concepts/{slug}.png";results.append(r)
for name in sorted(sec_themes,key=lambda n:(-sec_union[n],n)):
 r=build_theme(name,"sector");slug=SLUG.get(name,f"sector_{len(results)+1:02d}");r["path"]=f"sectors/{slug}.png";results.append(r)
pdf=PdfPages(OUT/"theme_cycles_2023_2026.pdf")
for r in results:draw(r,pdf=pdf,path=OUT/r["path"])
pdf.close()
js=[]
for r in results:
 js.append(dict(name=r["name"],kind=r["kind"],ths_n=r["ths_n"],basket_n=r["basket_n"],waves=r["waves"],path=r["path"],ret=round(r["ret"],1),maxdd=round(r["maxdd"],1),mdd_dt=r["mdd_dt"],hi=(r["hi"][0],r["hi"][1]),lo=(r["lo"][0],r["lo"][1]),peaks=[(str(d.date()),round(v,1)) for d,v in r["top_pk"]],troughs=[(str(d.date()),round(v,1)) for d,v in r["top_tr"]],heat_peaks=[(str(d.date()),round(v,1)) for d,v in r["heat_pk"]]))
(OUT/"theme_cycles.json").write_text(json.dumps(js,ensure_ascii=False,indent=1),encoding="utf-8")
lines=["# 2023-2026 同群主线主题逐个图（行业/概念）","","口径：同群波段内只取每轮龙头/中军；概念/行业（同花顺 taxonomy 2026-12-02）仅用于归类；指数/热度均只用同群龙头+中军，不再用同花顺全成员指数。","","- 全部图：theme_cycles_2023_2026.pdf；单个 PNG 在 concepts/、sectors/；","- 数据：theme_cycles.json；","- 主题选择：2023-2026 任一月同群 Top3 概念（48个）全部画；行业为月度Top3≥2次或累计Top3≥25次的行业。","","| 主题 | 类型 | 同花顺成员 | 同群篮子 | 区间收益 | 区间高 | 区间低 | 图 |","|---|---|---:|---:|---:|---|---|---|"]
for r in js:
 t="概念" if r["kind"]=="concept" else "行业";lines.append(f"| {r['name']} | {t} | {r['ths_n']} | {r['basket_n']} | {r['ret']:+.1f}% | {r['hi'][0]} {r['hi'][1]:.0f} | {r['lo'][0]} {r['lo'][1]:.0f} | [{r['path']}]({r['path']}) |")
(OUT/"README.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("themes",len(results),"concepts",sum(1 for r in results if r["kind"]=="concept"),"sectors",sum(1 for r in results if r["kind"]=="sector"))
for r in results[:10]:print(r["name"],r["kind"],r["ths_n"],r["basket_n"],r["waves"],round(r["ret"],1),r["hi"],r["lo"],r["path"])
