# -*- coding: utf-8 -*-
"""单个行业/概念的2023年至今波动折线：等权指数 + 同群热度，标注高潮/低谷。只读研究。
用法：
  python distillation/scripts/plot_concept_cycles.py --concept 机器人概念 --gallery
"""
from __future__ import annotations
import argparse,gzip,json,collections
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from scipy.signal import find_peaks

R=Path(__file__).resolve().parents[2];D=R/"distillation";A=D/"analysis"
Z=np.load(R/"artifacts/subjective/roles_20261213/prices.npz",allow_pickle=False)
DAYS=[str(x) for x in Z["days"]];CODES=[str(x) for x in Z["codes"]];POS={d:i for i,d in enumerate(DAYS)}
PCT=Z["pct_chg"];CLOSE=Z["close"];FACTOR=Z["factor"]
TAX=json.loads((R/"data/plugin/quantbox_taxonomy.json").read_text(encoding="utf-8"));BOARDS=TAX["boards"]
CONCEPT={v["name"]:set(m["code"] for m in (v.get("members") or [])) for v in BOARDS.values() if v.get("type")=="concept"}
SECTOR={v["name"]:set(m["code"] for m in (v.get("members") or [])) for v in BOARDS.values() if v.get("type")=="sector"}
W=json.load(gzip.open(R/"data/live/v7/roles/book_history_20261214.json.gz","rt",encoding="utf-8"))["waves"]
W=[x for x in W if "20230101"<=x["confirmed"]<="20261214"]
DATES=[d for d in DAYS if "20230101"<=d<="20261214"]
BASE="20221230";dates_all=[d for d in DAYS if BASE<=d<="20261214"]
# ---- index ----
def concept_index(members,vals=None):
    cols=[j for j,c in enumerate(CODES) if c in members]
    out={}
    for d in dates_all:
        t=POS[d];row=PCT[t,cols];ok=np.isfinite(row)
        out[d]=float(np.nanmean(row[ok]))/100 if ok.any() else 0.0
    s=pd.Series(out);s.index=pd.to_datetime(s.index)
    idx=100.0*(1+s).cumprod()
    idx.index=pd.to_datetime([d for d in dates_all]);return idx
# ---- heat ----
ROLE={}
for x in W:
    codes=set(c for c,m in x["members"].items() if int(m)&3)
    ROLE[x["confirmed"]]=ROLE.get(x["confirmed"],[])+[codes]
def heat_series(members):
    rows=[]
    for d in DATES:
        ws=ROLE.get(d,[]);hit=sum(1 for cs in ws if cs & members);rows.append((d,len(ws),hit))
    df=pd.DataFrame(rows,columns=["day","waves","hits"]);df["dt"]=pd.to_datetime(df.day);df=df.set_index("dt")
    df["heat20"]=df.hits.rolling(20,min_periods=5).sum()/df.waves.rolling(20,min_periods=5).sum()*100
    return df
# ---- extrema ----
def extrema(idx,dist=40,prom_frac=0.06):
    s=idx.dropna();sm=s.rolling(10,center=True,min_periods=3).mean();rng=max(1e-6,float(sm.max()-sm.min()));prom=prom_frac*rng
    pk,_=find_peaks(sm.values,distance=dist,prominence=prom)
    tr,_=find_peaks(-sm.values,distance=dist,prominence=prom)
    def rows(ii):
        out=[]
        for i in ii:
            d=s.index[i];out.append((d,float(s.iloc[i]),float(sm.iloc[i])))
        return sorted(out,key=lambda x:-x[1] if False else x[0])
    return rows(pk),rows(tr),prom
def top_extrema(rows,key_idx=1,reverse=True,n=4):
    return sorted(rows,key=lambda x:x[key_idx],reverse=reverse)[:n]
def max_dd(idx):
    s=idx.dropna();dd=s/s.cummax()-1;return float(dd.min()*100),str(dd.idxmin().date())
plt.rcParams["font.sans-serif"]=["Microsoft YaHei","SimHei","Arial Unicode MS"];plt.rcParams["axes.unicode_minus"]=False

def plot_main(name,kind="concept",out=None):
    members=(CONCEPT if kind=="concept" else SECTOR).get(name)
    if not members:raise SystemExit(f"not found {name}")
    idx=concept_index(members);idx=idx[idx.index>=pd.Timestamp("2023-01-03")]
    hs=heat_series(members)
    d=hs["heat20"].dropna();q80=float(d.quantile(.8));q20=float(d.quantile(.2))
    # extrema on raw idx
    pks,trs,prom=extrema(idx,dist=45,prom_frac=0.08)
    top_pk=top_extrema(pks,1,True,4);top_tr=top_extrema(trs,1,False,3)
    hpk,_=find_peaks(d.rolling(5,center=True,min_periods=2).mean().values,distance=40,prominence=5)
    heat_pk=[(d.index[i],float(d.iloc[i])) for i in hpk];heat_pk=sorted(heat_pk,key=lambda x:-x[1])[:3]
    fig=plt.figure(figsize=(16,10),dpi=170);gs=fig.add_gridspec(2,1,height_ratios=[2.5,1.0],hspace=0.16,left=0.07,right=0.94,top=0.91,bottom=0.08)
    ax=fig.add_subplot(gs[0]);axh=fig.add_subplot(gs[1],sharex=ax)
    # high/low heat spans on both
    high=(hs.heat20>=q80);low=(hs.heat20<=q20)
    def spans(mask,color,alpha,label):
        s=mask.fillna(False).astype(int);st=None;first=True
        for dt,v in s.items():
            if v and st is None:st=dt
            if (not v or dt==s.index[-1]) and st is not None:
                en=dt;ax.axvspan(st,en,color=color,alpha=alpha,lw=0,label=label if first else None);axh.axvspan(st,en,color=color,alpha=alpha,lw=0);first=False;st=None
    spans(high,"#e74c3c",0.08,"同群热度高位(≥80分位)");spans(low,"#3498db",0.08,"同群热度低位(≤20分位)")
    ax.plot(idx.index,idx.values,color="#123b5d",lw=1.9,label=f"{name} 等权指数（2022-12-30=100）")
    ax.plot(idx.index,idx.rolling(20,min_periods=5).mean().values,color="#e67e22",lw=1.1,label="20日均线")
    for dt,v,_ in top_pk:
        ax.scatter([dt],[v],color="#c0392b",s=36,zorder=5);ax.annotate(f"高潮\n{dt.date()} {v:.0f}",(dt,v),xytext=(0,12),textcoords="offset points",ha="center",fontsize=7.6,color="#a93226",bbox=dict(facecolor="white",alpha=0.78,edgecolor="none",pad=1.0))
    for dt,v,_ in top_tr:
        ax.scatter([dt],[v],color="#1e8449",s=36,zorder=5);ax.annotate(f"低谷\n{dt.date()} {v:.0f}",(dt,v),xytext=(0,-24),textcoords="offset points",ha="center",fontsize=7.6,color="#196f3d",bbox=dict(facecolor="white",alpha=0.78,edgecolor="none",pad=1.0))
    ax.set_ylabel("等权指数（2022-12-30=100）");ax.grid(alpha=0.25);ax.legend(loc="upper left",ncol=3,frameon=True,facecolor="white",framealpha=0.85,edgecolor="none",fontsize=8.4)
    ax.set_title(f"{name}：2023年至今波动与同群热度（高潮/低谷）",fontsize=15.5,fontweight="bold",loc="left",pad=12)
    # heat panel
    axh.plot(hs.index,hs.heat20,color="#8e44ad",lw=1.6,label=f"同群热度：20日{name}波段占比（%）")
    axh.fill_between(hs.index,0,hs.heat20,color="#8e44ad",alpha=0.12)
    axh.axhline(q80,color="#c0392b",ls=":",lw=0.9);axh.axhline(q20,color="#2980b9",ls=":",lw=0.9)
    for dt,v in heat_pk:
        axh.scatter([dt],[v],color="#c0392b",s=28,zorder=5);axh.annotate(f"{dt.date()} {v:.0f}%",(dt,v),xytext=(0,7),textcoords="offset points",ha="center",fontsize=7.2,color="#7b241c")
    axh.set_ylabel("同群热度（%）");axh.grid(alpha=0.25);axh.legend(loc="upper left",frameon=False,fontsize=8.4)
    for a in (ax,axh):
        a.xaxis.set_major_locator(mdates.MonthLocator(interval=3));a.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        for sp in ("top","right"):a.spines[sp].set_visible(False)
    ax.set_xlim(pd.Timestamp("2023-01-01"),pd.Timestamp("2026-12-20"))
    fig.text(0.07,0.025,"数据：同花顺概念成员（taxonomy 2026-12-02）等权指数（回溯，未去幸存者偏差）；同群热度=20日角色库同群波段中涉及该概念的比例；仅研究，不构成投资建议。",fontsize=8.0,color="#555")
    out=out or (A/f"2023_2026_{name}_cycle.png");fig.savefig(out,bbox_inches="tight",facecolor="white");plt.close(fig)
    return dict(name=name,members=len(members),idx=idx,heat=hs,peaks=top_pk,troughs=top_tr,heat_peaks=heat_pk,q80=q80,q20=q20,out=str(out))
def plot_gallery(names,out=None):
    n=len(names);cols=2;rows=(n+1)//2
    fig,axes=plt.subplots(rows,cols,figsize=(15,4.0*rows),dpi=160);axes=np.array(axes).reshape(-1)
    for ax,name in zip(axes,names):
        members=CONCEPT.get(name) or SECTOR.get(name)
        if not members:ax.set_visible(False);continue
        idx=concept_index(members);idx=idx[idx.index>=pd.Timestamp("2023-01-03")]
        ax.plot(idx.index,idx.values,color="#123b5d",lw=1.5)
        ax.plot(idx.index,idx.rolling(20,min_periods=5).mean().values,color="#e67e22",lw=0.9)
        mx,mn=idx.idxmax(),idx.idxmin()
        ax.scatter([mx],[idx[mx]],color="#c0392b",s=24,zorder=5);ax.annotate(f"高 {mx.date()} {idx[mx]:.0f}",(mx,idx[mx]),xytext=(0,6),textcoords="offset points",ha="center",fontsize=7,color="#a93226")
        ax.scatter([mn],[idx[mn]],color="#1e8449",s=24,zorder=5);ax.annotate(f"低 {mn.date()} {idx[mn]:.0f}",(mn,idx[mn]),xytext=(0,-12),textcoords="offset points",ha="center",fontsize=7,color="#196f3d")
        ax.set_title(f"{name}（{len(members)}只）",fontsize=11,fontweight="bold",loc="left");ax.grid(alpha=0.22)
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=6));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        for sp in ("top","right"):ax.spines[sp].set_visible(False)
    for ax in axes[len(names):]:ax.set_visible(False)
    fig.suptitle("2023年至今典型行业/概念等权指数（单概念，2022-12-30=100）",fontsize=15.5,fontweight="bold",x=0.07,ha="left",y=0.995)
    fig.text(0.07,0.012,"数据：同花顺概念/行业成员（taxonomy 2026-12-02）等权指数；红=区间高点、绿=区间低点；回溯指数，未去幸存者偏差；仅研究。",fontsize=8,color="#555")
    fig.tight_layout(rect=(0,0.025,1,0.97));out=out or (A/"2023_2026_concept_cycles_gallery.png");fig.savefig(out,bbox_inches="tight",facecolor="white");plt.close(fig)
    return str(out)
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--concept",default="机器人概念");ap.add_argument("--sector",default="");ap.add_argument("--gallery",action="store_true");ap.add_argument("--gallery-names",default="机器人概念,人形机器人,CPO,创新药,小金属概念,商业航天,文化传媒概念,存储芯片");a=ap.parse_args()
    kind="sector" if a.sector else "concept";name=a.sector or a.concept
    r=plot_main(name,kind)
    print("name",r["name"],"members",r["members"],"peaks",[(str(d.date()),round(v,1)) for d,v,_ in r["peaks"]],"troughs",[(str(d.date()),round(v,1)) for d,v,_ in r["troughs"]],"heat_peaks",[(str(d.date()),round(v,1)) for d,v in r["heat_peaks"]],"maxdd",max_dd(r["idx"]),"last",round(float(r["idx"].iloc[-1]),1))
    # save robot daily series
    if r["name"]=="机器人概念":
        pd.DataFrame({"day":r["idx"].index.strftime("%Y%m%d"),"index":r["idx"].values}).to_csv(A/"2023_2026_robot_concept_index.csv",index=False,encoding="utf-8-sig")
        r["heat"].to_csv(A/"2023_2026_robot_concept_heat.csv",encoding="utf-8-sig")
    if a.gallery:
        names=[x.strip() for x in a.gallery_names.split(",") if x.strip()];print("gallery",plot_gallery(names))
if __name__=="__main__":main()
