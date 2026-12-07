"""Draw the research accounts and a rebased view of the last calendar year."""
from datetime import datetime
import csv

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import ScalarFormatter, PercentFormatter
import numpy as np

from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier as study


def main():
    available = {font.name for font in font_manager.fontManager.ttflist}
    font = next((f for f in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC") if f in available), None)
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), layout="constrained")
    series = [("control", "现行基准", "#374151"),
              ("time_selected", "按 2022–2025 选参", "#b5492f"),
              ("stock_bull_7_28_56", "个股 7/28/56 多头", "#00766c")]
    for name,title,color in series:
        report = study.read(scan.OUT / "core/details" / (name + ".json"))
        dates = [datetime.strptime(d,"%Y%m%d") for d in report["days"]]
        start = next(i for i,d in enumerate(dates) if d.year == 2026) - 1
        values = np.array(report["net_nav"])
        axes[0].plot(dates,values,label=title,color=color,linewidth=1.4)
        axes[1].plot(dates[start:],values[start:]/values[start],label=title,color=color,linewidth=1.6)
    axes[0].set_yscale("log")
    axes[0].set_yticks([1,2,5,10,20,50])
    axes[0].yaxis.set_major_formatter(ScalarFormatter())
    axes[0].set_xlim(dates[0],dates[-1])
    axes[0].set_ylabel("扣费后账户净值（初始为 1）")
    axes[0].set_title("全期净值，对数刻度", loc="left")
    axes[0].xaxis.set_major_locator(mdates.YearLocator())
    axes[0].xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    axes[1].set_title("2026 年净值，以上年末为 1",loc="left")
    axes[1].xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1,3,5,7,9,11]))
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%m月"))
    for ax in axes:
        ax.spines[["top","right"]].set_visible(False)
        ax.grid(axis="y",alpha=.22)
        ax.axhline(1,color="#777777",linewidth=.6,linestyle="--")
    axes[0].legend(loc="upper left",frameon=False)
    fig.savefig(scan.OUT / "core/nav_comparison.png",dpi=165)
    plt.close(fig)
    if (scan.OUT/"pareto_union.csv").is_file():
        draw_frontier()


def draw_frontier():
    with (scan.OUT/"pareto_union.csv").open(encoding="utf-8-sig",newline="") as f:
        front = list(csv.DictReader(f))
    win = [float(r["win"]) for r in front]
    net = [float(r["net_pct"]) for r in front]
    fig,ax = plt.subplots(figsize=(8.6,4.3),layout="constrained")
    ax.scatter(win,net,label="互不支配的历史组合",s=40,color="#00766c")
    for r,label,color in (("control","现行基准","#374151"),("stock_bull_7_28_56","仅加个股多头","#b5492f")):
        p = study.read(scan.OUT/"core/details"/(r+".json"))["periods"]["full"]
        ax.scatter(p["win"],p["net"],label=label,s=68,color=color,marker="D")
    ax.set_xlabel("已平仓交易净胜率")
    ax.set_ylabel("五年累计净收益")
    for axis in (ax.xaxis,ax.yaxis):
        axis.set_major_formatter(PercentFormatter(xmax=100,decimals=0))
    ax.set_title("两套完整网格的历史前沿，至少 91 笔平仓",loc="left")
    ax.spines[["top","right"]].set_visible(False)
    ax.grid(axis="y",alpha=.22)
    ax.legend(frameon=False,loc="upper right")
    fig.savefig(scan.OUT/"pareto_union.png",dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    main()
