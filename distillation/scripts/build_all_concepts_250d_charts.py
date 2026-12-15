# -*- coding: utf-8 -*-
"""387个同花顺概念的近250交易日区间走势折线图。
窗口 i-250..i；指数=同群弹性票高波动篮子（2022-12-30=100）；标注250日高/低/当前与区间位置。
"""
import json,re
from pathlib import Path
import numpy as np,pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.backends.backend_pdf import PdfPages
R=Path(__file__).resolve().parents[2];OUT=R/"distillation/analysis/all_concepts_250";CH=OUT/"charts";CH.mkdir(exist_ok=True)
for f in CH.glob("*.png"):f.unlink()
rows=json.loads((OUT/"all_concepts_position_tickets.json").read_text(encoding="utf-8"))
df=pd.read_csv(OUT/"all_concepts_index_daily.csv",index_col=0,parse_dates=True)
tax=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"))["boards"]
CODE={v["name"]:v.get("code","") for v in tax.values() if v.get("type")=="concept"}
valid=[x for x in rows if x["position_pct"] is not None and x["name"] in df.columns]
def safe_code(name):
 code=str(CODE.get(name,"")).replace(".","_").replace(":","_")
 return re.sub(r"[/\\?*\"<>|]","_",code)
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
def plot_one(x,pdf=None,path=None):
 name=x["name"];s=df[name];win=s.iloc[-251:];hi=x["high"];lo=x["low"];cur=x["current"];hd=x["high_date"];ld=x["low_date"];pos=x["position_pct"];vol=x["basket_vol"]
 t=x["ticket"] or {};w=x["least_ticket"] or {}
 fig,ax=plt.subplots(figsize=(12,5.8),dpi=125)
 ax.fill_between(win.index,lo,hi,color="#f3c6bd",alpha=0.18,label="250日高低区间")
 ax.axhline(hi,color="#c0392b",ls="--",lw=0.9,alpha=0.8);ax.axhline(lo,color="#1e8449",ls="--",lw=0.9,alpha=0.8)
 ax.plot(win.index,win.values,color="#b03a2e",lw=1.8,label="同群弹性票等权指数")
 # points
 ax.scatter([pd.Timestamp(hd)],[hi],color="#c0392b",s=28,zorder=5);ax.scatter([pd.Timestamp(ld)],[lo],color="#1e8449",s=28,zorder=5);ax.scatter([win.index[-1]],[cur],color="#1f4e79",s=32,zorder=6)
 ax.annotate(f"250日高 {hd} {hi:.1f}",(pd.Timestamp(hd),hi),xytext=(-10,8),textcoords="offset points",ha="right",fontsize=7.5,color="#a93226",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 ax.annotate(f"250日低 {ld} {lo:.1f}",(pd.Timestamp(ld),lo),xytext=(-10,-14),textcoords="offset points",ha="right",fontsize=7.5,color="#196f3d",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 ax.annotate(f"当前 {win.index[-1].date()} {cur:.1f}",(win.index[-1],cur),xytext=(-12,12),textcoords="offset points",ha="right",fontsize=7.5,color="#1f4e79",bbox=dict(facecolor="white",alpha=0.8,edgecolor="none",pad=1))
 # info box
 info=f"区间位置 {pos:.2f}%\n250日高 {hi:.1f}（{hd}）\n250日低 {lo:.1f}（{ld}）\n当前 {cur:.1f}（{win.index[-1].date()}）\n篮子波动 {vol:.0f}%"
 ax.text(0.985,0.97,info,transform=ax.transAxes,ha="right",va="top",fontsize=7.8,color="#333",bbox=dict(facecolor="white",alpha=0.86,edgecolor="#ddd",pad=4))
 ymin=min(win.min(),lo);ymax=max(win.max(),hi);pad=max(1e-6,(ymax-ymin)*0.14);ax.set_ylim(ymin-pad,ymax+pad)
 ax.set_xlim(win.index[0]-pd.Timedelta(days=2),win.index[-1]+pd.Timedelta(days=3))
 ax.set_ylabel("同群弹性票等权指数（2022-12-30=100）");ax.grid(alpha=0.22)
 ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
 ax.xaxis.set_minor_locator(mdates.MonthLocator(interval=1))
 for sp in ("top","right"):ax.spines[sp].set_visible(False)
 ax.legend(loc="upper left",frameon=False,fontsize=7.4)
 ax.set_title(f"{name}｜近250交易日区间走势（区间位置 {pos:.2f}%）",fontsize=12.2,fontweight="bold",loc="left",pad=10)
 fig.text(0.01,0.012,f"同花顺{ x['ths_n'] }只 → 同群相关{ x['related_n'] } → 同群弹性{ x['elastic_n'] } → 篮子{ x['basket_n'] }；窗口 i-250..i（251个交易日）；代表最多 {t.get('name','—')}×{t.get('occurrences','—')}；出现最少 {w.get('name','—')}×{w.get('occurrences','—')}；仅研究。",fontsize=6.8,color="#555")
 fig.subplots_adjust(left=0.075,right=0.975,top=0.90,bottom=0.14)
 if path:fig.savefig(path,bbox_inches="tight",facecolor="white")
 if pdf is not None:pdf.savefig(fig,bbox_inches="tight",facecolor="white")
 plt.close(fig)
pdf=PdfPages(OUT/"all_concepts_250d_trend.pdf")
for x in valid:
 code=safe_code(x["name"])
 path=CH/(code+".png")
 plot_one(x,pdf=pdf,path=path)
pdf.close()
# index markdown
lines=["# 387个同花顺概念：近250交易日区间走势图","","- 图 PDF：all_concepts_250d_trend.pdf（387页，按区间位置从高到低）；单图：charts/<THS代码>.png；","- 窗口：i-250..i（当日+此前250交易日，共251个交易日）；指数=同群弹性票高波动篮子（2022-12-30=100）；标注250日高/低/当前位置；","- 图例：红线=同群弹性票等权；粉带=250日高低区间；红/绿虚线=250日高/低；蓝点=当前；","","| 排名 | 概念 | THS代码 | 区间位置 | 当前 | 250日高 | 250日低 | 图 |","|---:|---|---|---:|---:|---:|---:|---|"]
for i,x in enumerate(valid,1):
 code=safe_code(x["name"])
 lines.append(f"| {i} | {x['name']} | {CODE.get(x['name'],'')} | {x['position_pct']:.2f}% | {x['current']:.1f} | {x['high']:.1f} | {x['low']:.1f} | [图](charts/{code}.png) |")
(OUT/"TREND_250D_README.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
print("charts",len(valid),"pdf MB",round((OUT/"all_concepts_250d_trend.pdf").stat().st_size/1e6,2))
