# -*- coding: utf-8 -*-
"""2023年至今：上证指数、20日滚动波动率、同群热度折线图。只读研究。"""
from __future__ import annotations
import gzip,json,collections
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.ticker import FuncFormatter

R=Path(__file__).resolve().parents[2];D=R/"distillation";A=D/"analysis"
CTX=json.loads((A/"context_daily.json").read_text(encoding="utf-8"))
DATES=[d for d in sorted(CTX) if "20230101"<=d<="20261214"]
S=pd.DataFrame({"day":DATES,"close":[CTX[d].get("close") for d in DATES],"ret1":[CTX[d].get("ret1") for d in DATES],"ma20":[CTX[d].get("ma20") for d in DATES],"ma60":[CTX[d].get("ma56") for d in DATES]})
S["dt"]=pd.to_datetime(S.day);S=S.set_index("dt")
S["vol20"]=S.ret1.rolling(20,min_periods=10).std()*np.sqrt(242)

W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
SEC={}
for k,v in BOARDS.items():
 if v.get("type")!="sector":continue
 for m in v.get("members") or []:SEC.setdefault(m["code"],set()).add(v["name"])
by=collections.defaultdict(list)
for x in W:by[x["confirmed"]].append(x)
rows=[]
for d in DATES:
 ws=by.get(d,[]);cnt=collections.Counter();n=0
 for x in ws:
  for c,m in x["members"].items():
   if int(m)&3:
    n+=1
    for s in SEC.get(c,()):cnt[s]+=1
 top=cnt.most_common(1)[0] if cnt else (None,0)
 rows.append(dict(day=d,waves=len(ws),role_n=n,top_sector=top[0],top_share=(top[1]/n if n else np.nan)))
G=pd.DataFrame(rows);G["dt"]=pd.to_datetime(G.day);G=G.set_index("dt")
S["wave20"]=G.waves.rolling(20,min_periods=5).mean()
S["conc20"]=G.top_share.rolling(20,min_periods=5).mean()*100
G.to_csv(A/"2023_2026_same_group_daily.csv",encoding="utf-8-sig",index=False)
S.reset_index().to_csv(A/"2023_2026_market_series.csv",encoding="utf-8-sig",index=False)

plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False
fig=plt.figure(figsize=(16,11.5),dpi=170)
gs=fig.add_gridspec(3,1,height_ratios=[2.4,1.1,1.1],hspace=0.28,left=0.06,right=0.94,top=0.93,bottom=0.07)
ax1=fig.add_subplot(gs[0]);ax2=fig.add_subplot(gs[1],sharex=ax1);ax3=fig.add_subplot(gs[2],sharex=ax1)
# 阶段色带
bands=[("2023-01-03","2023-05-31","AI/信创/传媒/中特估"),("2023-07-01","2023-08-31","地产/券商"),("2023-10-01","2023-11-30","华为汽车/传媒"),("2024-02-01","2024-04-30","AI/算力→有色"),("2024-09-01","2024-10-31","政策转向/半导体"),("2025-01-02","2025-06-30","机器人/AI"),("2025-09-01","2025-10-31","PCB/CPO/有色"),("2026-04-01","2026-06-30","CPO/PCB/半导体"),("2026-10-01","2026-10-31","汽车零部件")]
for i,(a,b,lab) in enumerate(bands):
 ax1.axvspan(pd.Timestamp(a),pd.Timestamp(b),color="#2c7fb8" if i%2==0 else "#7fcdbb",alpha=0.09,lw=0)
 ax1.text(pd.Timestamp(a)+(pd.Timestamp(b)-pd.Timestamp(a))/2,0.955-i%2*0.085,lab,transform=ax1.get_xaxis_transform(),ha="center",va="top",fontsize=7.6,color="#1f4e5f",bbox=dict(facecolor="white",alpha=0.72,edgecolor="none",pad=1.0))
# 面板1
ax1.plot(S.index,S.close,color="#123b5d",lw=1.9,label="上证指数")
ax1.plot(S.index,S.ma20,color="#e67e22",lw=1.0,label="MA20")
ax1.plot(S.index,S.ma60,color="#7f8c8d",lw=1.0,ls="--",label="MA56")
ax1.set_ylabel("上证指数（点）");ax1.set_title("2023年至今：上证指数走势、20日滚动波动率与同群热度",fontsize=16,fontweight="bold",loc="left",pad=14)
ax1.legend(loc="lower right",ncol=3,frameon=True,facecolor="white",framealpha=0.85,edgecolor="none",fontsize=9);ax1.grid(alpha=0.25)
# 面板2
ax2.plot(S.index,S.vol20,color="#c0392b",lw=1.4,label="20日滚动年化波动率")
ax2.fill_between(S.index,0,S.vol20,color="#c0392b",alpha=0.12)
ax2.axhline(S.vol20.mean(),color="#c0392b",ls=":",lw=0.9,alpha=0.7)
ax2.set_ylabel("年化波动率（%）");ax2.grid(alpha=0.25);ax2.legend(loc="upper left",frameon=False,fontsize=9)
# 面板3
ax3.plot(S.index,S.wave20,color="#2e7d32",lw=1.5,label="同群20日平均波段数（左轴）")
ax3.set_ylabel("同群20日平均波段数");ax3.grid(alpha=0.25)
ax3b=ax3.twinx();ax3b.plot(S.index,S.conc20,color="#8e44ad",lw=1.3,label="主线集中度20日均值（右轴）");ax3b.set_ylabel("主线集中度（%）",color="#8e44ad");ax3b.tick_params(axis="y",colors="#8e44ad")
h1,l1=ax3.get_legend_handles_labels();h2,l2=ax3b.get_legend_handles_labels();ax3.legend(h1+h2,l1+l2,loc="upper left",frameon=False,fontsize=8.5,ncol=2)
for ax in (ax1,ax2,ax3):
 ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
 for sp in ("top","right"):ax.spines[sp].set_visible(False)
ax1.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
fig.text(0.06,0.025,"数据：上证指数与角色库同群波段（book_history_20261214）；同群热度按波段数与龙头/中军行业集中度；2023-01-03~2026-12-14。仅研究，不构成投资建议。",fontsize=8.2,color="#555")
fig.savefig(A/"2023_2026_market_volatility.png",bbox_inches="tight",facecolor="white")
plt.close(fig)
# 统计
first=S.close.dropna().iloc[0];last=S.close.dropna().iloc[-1]
print("range",first,last,"ret%",round((last/first-1)*100,2),"maxvol",round(S.vol20.max(),2),"maxvol_date",str(S.vol20.idxmax().date()),"n",len(S),"waves",len(W),"dates",len(by))
print("year_end",[(d,CTX[d]["close"]) for d in ["20221230","20231229","20241231","20251231","20261214"] if d in CTX])

# 单图：上证指数波动折线
fig2,ax=plt.subplots(figsize=(16,7),dpi=170)
for i,(a,b,lab) in enumerate(bands):
 ax.axvspan(pd.Timestamp(a),pd.Timestamp(b),color="#2c7fb8" if i%2==0 else "#7fcdbb",alpha=0.10,lw=0)
 ax.text(pd.Timestamp(a)+(pd.Timestamp(b)-pd.Timestamp(a))/2,0.955-i%2*0.085,lab,transform=ax.get_xaxis_transform(),ha="center",va="top",fontsize=8.0,color="#1f4e5f",bbox=dict(facecolor="white",alpha=0.72,edgecolor="none",pad=1.0))
ax.plot(S.index,S.close,color="#123b5d",lw=2.0,label="上证指数")
ax.plot(S.index,S.ma20,color="#e67e22",lw=1.0,label="MA20")
ax.plot(S.index,S.ma60,color="#7f8c8d",lw=1.0,ls="--",label="MA56")
ax.set_title("2023年至今上证指数波动折线（2023-01-03 ~ 2026-12-14）",fontsize=16,fontweight="bold",loc="left",pad=14)
ax.set_ylabel("上证指数（点）");ax.legend(loc="lower right",ncol=3,frameon=True,facecolor="white",framealpha=0.85,edgecolor="none",fontsize=9);ax.grid(alpha=0.25)
for sp in ("top","right"):ax.spines[sp].set_visible(False)
ax.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
fig2.text(0.06,0.025,"数据：上证指数（context_daily）；阶段主题来自角色库同群波段与同花顺行业/概念；仅研究，不构成投资建议。",fontsize=8.2,color="#555")
fig2.savefig(A/"2023_2026_sse_line.png",bbox_inches="tight",facecolor="white");plt.close(fig2)
