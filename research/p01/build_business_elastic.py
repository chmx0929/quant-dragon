# -*- coding: utf-8 -*-
"""重做：全量388同花顺概念的业务相关弹性票、250日区间位置与近250日走势图。
pipeline: THS成员 -> 同群相关 -> 业务相关 -> 同群弹性 -> 高波动篮子(<=20)
业务相关 = 主营直接含概念关键词 OR 核心行业(成员占比>=10%) OR (概念内总市值前10%龙头 AND 简介提及业务)
非PIT：概念成员/业务/市值均为2026-12当前快照；仅研究，不改P01。
输出：distillation/analysis/business_elastic_250/（346张图、PDF、JSON、CSV、README）。
"""
from __future__ import annotations
import json,re,collections,math
from pathlib import Path
import numpy as np,pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.backends.backend_pdf import PdfPages
from business_filter import Data
R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/business_elastic_250";CH=OUT/"charts";CH.mkdir(parents=True,exist_ok=True)
for f in CH.glob("*.png"):f.unlink()
d=Data();CODE={v["name"]:v.get("code","") for v in d.tax.values() if v.get("type")=="concept"}
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={x:i for i,x in enumerate(DAYS)};CPOS={x:i for i,x in enumerate(CODES)};PCT=Z["pct_chg"]
DATES=[x for x in DAYS if "20230101"<=x<="20261214"];BASE="20221230";ALLD=[x for x in DAYS if BASE<=x<="20261214"];IDX=[POS[x] for x in DATES]
def vol(code):
 j=CPOS.get(code)
 if j is None:return 0.0
 return float(np.nanstd(PCT[IDX,j])*np.sqrt(242))
def idx_basket(codes):
 cols=[CPOS[c] for c in codes];out=[]
 for day in ALLD:
  t=POS[day];row=PCT[t,cols];ok=np.isfinite(row);out.append(float(np.nanmean(row[ok]))/100 if ok.any() else 0.0)
 s=pd.Series(out,index=pd.to_datetime(ALLD));return 100.0*(1+s).cumprod()
# first pass classify + basket
items=[]
for name in sorted(d.CM):
 rec=dict(name=name,ths_n=d.CN.get(name,0),status="ok",related_n=0,business_n=0,elastic_n=0,basket_n=0)
 if d.is_style(name):
  rec["status"]="style";items.append(rec);continue
 cls=d.classify(name);rel=cls["related"];biz=cls["biz"];ela=cls["elastic"]
 rec.update(related_n=len(rel),business_n=len(biz),elastic_n=len(ela))
 if not rel:rec["status"]="no_related";items.append(rec);continue
 if not biz:rec["status"]="no_business";items.append(rec);continue
 if not ela:rec["status"]="no_elastic";items.append(rec);continue
 basket=sorted(ela,key=lambda c:-vol(c))[:20];rec["basket"]=basket;rec["basket_n"]=len(basket);rec["bizdetail"]=cls["detail"];items.append(rec)
# occurrence across valid business concepts
occ=collections.Counter()
for it in items:
 for c in it.get("basket",[]):occ[c]+=1
# index/range/tickets
rows=[];daily={}
for it in items:
 rec={k:it.get(k) for k in ["name","ths_n","status","related_n","business_n","elastic_n","basket_n"]};rec.update(current=None,high=None,low=None,high_date=None,low_date=None,position_pct=None,distance_high_pct=None,basket_vol=None,ticket=None,least_ticket=None,eligible_n=0)
 if it["status"]=="ok":
  name=it["name"];basket=it["basket"];idx=idx_basket(basket);idx=idx[idx.index>=pd.Timestamp("2023-01-03")];daily[name]=idx;win=idx.iloc[-251:]
  hi=float(win.max());hidx=win.idxmax();lo=float(win.min());lidx=win.idxmin();cur=float(idx.iloc[-1]);pos=(cur-lo)/(hi-lo)*100 if hi>lo else 50.0
  rec.update(current=round(cur,1),high=round(hi,1),low=round(lo,1),high_date=str(hidx.date()),low_date=str(lidx.date()),position_pct=round(pos,2),distance_high_pct=round((cur/hi-1)*100,2),basket_vol=round(float(np.mean([vol(c) for c in basket])),1))
  cand=[]
  for c in basket:
   m=d.MV.get(c,0.0)
   if 0<m<=800 and d.ok(c):cand.append(dict(code=c,name=d.name(c),occurrences=int(occ[c]),vol=round(vol(c),1),mv_yi=round(m,1)))
  rec["eligible_n"]=len(cand)
  if cand:
   rec["ticket"]=sorted(cand,key=lambda z:(-z["occurrences"],-z["vol"],z["code"]))[0]
   rec["least_ticket"]=sorted(cand,key=lambda z:(z["occurrences"],-z["vol"],z["code"]))[0]
 rows.append(rec)
rows.sort(key=lambda x:(-(x["position_pct"] if x["position_pct"] is not None else -999),x["name"]))
(OUT/"business_position_tickets.json").write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding="utf-8")
df=pd.DataFrame(daily);df.index=pd.to_datetime(df.index);df.to_csv(OUT/"business_index_daily.csv",encoding="utf-8-sig")
# charts for valid
valid=[x for x in rows if x["position_pct"] is not None]
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
def safe_code(name):
    s=str(CODE.get(name,'')).replace('.','_').replace(':','_')
    for ch in '/\\?*\"<>|':
        s=s.replace(ch,'_')
    return s
def plot_one(x,pdf,path):
 name=x["name"];s=daily[name];win=s.iloc[-251:];hi=x["high"];lo=x["low"];cur=x["current"];hd=x["high_date"];ld=x["low_date"];pos=x["position_pct"];vol=x["basket_vol"]
 t=x["ticket"] or {};w=x["least_ticket"] or {}
 fig,ax=plt.subplots(figsize=(12,5.8),dpi=125)
 ax.fill_between(win.index,lo,hi,color="#f3c6bd",alpha=0.18,label="250日高低区间");ax.axhline(hi,color="#c0392b",ls="--",lw=0.9,alpha=0.8);ax.axhline(lo,color="#1e8449",ls="--",lw=0.9,alpha=0.8)
 ax.plot(win.index,win.values,color="#b03a2e",lw=1.8,label="同群弹性票等权指数")
 ax.scatter([pd.Timestamp(hd)],[hi],color="#c0392b",s=28,zorder=5);ax.scatter([pd.Timestamp(ld)],[lo],color="#1e8449",s=28,zorder=5);ax.scatter([win.index[-1]],[cur],color="#1f4e79",s=32,zorder=6)
 ax.annotate(f"250日高 {hd} {hi:.1f}",(pd.Timestamp(hd),hi),xytext=(-10,8),textcoords="offset points",ha="right",fontsize=7.5,color="#a93226",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 ax.annotate(f"250日低 {ld} {lo:.1f}",(pd.Timestamp(ld),lo),xytext=(-10,-14),textcoords="offset points",ha="right",fontsize=7.5,color="#196f3d",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 ax.annotate(f"当前 {win.index[-1].date()} {cur:.1f}",(win.index[-1],cur),xytext=(-12,12),textcoords="offset points",ha="right",fontsize=7.5,color="#1f4e79",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 info=f"区间位置 {pos:.2f}%\n250日高 {hi:.1f}（{hd}）\n250日低 {lo:.1f}（{ld}）\n当前 {cur:.1f}（{win.index[-1].date()}）\n篮子波动 {vol:.0f}%"
 ax.text(0.985,0.97,info,transform=ax.transAxes,ha="right",va="top",fontsize=7.8,color="#333",bbox=dict(facecolor="white",alpha=0.86,edgecolor="#ddd",pad=4))
 ymin=min(win.min(),lo);ymax=max(win.max(),hi);pad=max(1e-6,(ymax-ymin)*0.14);ax.set_ylim(ymin-pad,ymax+pad);ax.set_xlim(win.index[0]-pd.Timedelta(days=2),win.index[-1]+pd.Timedelta(days=3))
 ax.set_ylabel("同群弹性票等权指数（2022-12-30=100）");ax.grid(alpha=0.22);ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
 for sp in ("top","right"):ax.spines[sp].set_visible(False)
 ax.legend(loc="upper left",frameon=False,fontsize=7.4);ax.set_title(f"{name}｜近250交易日区间走势（区间位置 {pos:.2f}%）",fontsize=12.2,fontweight="bold",loc="left",pad=10)
 fig.text(0.01,0.012,f"同花顺{x['ths_n']} → 同群相关{x['related_n']} → 业务相关{x['business_n']} → 同群弹性{x['elastic_n']} → 篮子{x['basket_n']}；窗口i-250..i（251交易日）；代表最多 {t.get('name','—')}×{t.get('occurrences','—')}；出现最少 {w.get('name','—')}×{w.get('occurrences','—')}；仅研究。",fontsize=6.6,color="#555")
 fig.subplots_adjust(left=0.075,right=0.975,top=0.90,bottom=0.14);fig.savefig(path,bbox_inches="tight",facecolor="white");pdf.savefig(fig,bbox_inches="tight",facecolor="white");plt.close(fig)
pdf=PdfPages(OUT/"business_elastic_250d_trend.pdf")
for x in valid:plot_one(x,pdf,CH/(safe_code(x["name"])+".png"))
pdf.close()
# index README
lines=["# 业务相关弹性票版：388概念区间位置与250日走势","","- 口径：THS成员→同群相关→业务相关→同群弹性→篮子（高波动前20，剔除ST/退市）；","- 业务相关：主营描述含概念关键词 或 所属行业为概念核心行业（成员占比>=10%） 或 概念内总市值前10%龙头且简介提及业务；","- 区间：250交易日窗口i-250..i；位置=(当前-低)/(高-低)；当前2026-12-11；","- 代表票：市值<=800亿；业务相关有效概念表内出现次数最多/最少；同次数取波动率更大；","- 图：business_elastic_250d_trend.pdf（有效概念各1页）；charts/<THS代码>.png；数据：business_position_tickets.json、business_index_daily.csv；","","| 排名 | 概念 | THS代码 | 区间位置 | 当前 | 250日高 | 250日低 | 代表最多 | 出现最少 | 图 |","|---:|---|---|---:|---:|---:|---:|---|---|---|"]
for i,x in enumerate(valid,1):
 t=x["ticket"] or {};w=x["least_ticket"] or {}
 lines.append(f"| {i} | {x['name']} | {CODE.get(x['name'],'')} | {x['position_pct']:.2f}% | {x['current']:.1f} | {x['high']:.1f} | {x['low']:.1f} | {t.get('name','—')}({t.get('code','—')})×{t.get('occurrences','—')} | {w.get('name','—')}({w.get('code','—')})×{w.get('occurrences','—')} | [图](charts/{safe_code(x['name'])}.png) |")
(OUT/"README.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("total",len(rows),"valid",len(valid),"pdfMB",round((OUT/"business_elastic_250d_trend.pdf").stat().st_size/1e6,2))
from collections import Counter
print("status",Counter(x["status"] for x in rows))
for nm in ["白酒概念","机器人概念","华为昇腾","DeepSeek概念","CPO","黄金概念"]:
 x=next((r for r in rows if r["name"]==nm),None);print(nm,x["status"],x["ths_n"],x["related_n"],x["business_n"],x["elastic_n"],x["basket_n"],x["position_pct"],x["ticket"]["name"] if x["ticket"] else None,x["least_ticket"]["name"] if x["least_ticket"] else None)
