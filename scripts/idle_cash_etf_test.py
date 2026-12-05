# -*- coding: utf-8 -*-
"""空仓资金利用测试：空仓日改持 ETF（纳指100 / 纳指科技 / 国债 / 货币）vs 现金。

方法
----
策略日收益 r_s = nav[t]/nav[t-1]-1（来自 v7_nav.py 的日频净值，已含 T+1 与换仓时序）。
空仓日（当日无持仓）改吃 ETF 的 close-to-close 日收益 r_e。
组合日收益 = r_e（空仓日） / r_s（持仓日）。
注：close-to-close 近似（真实可在开盘切换），误差远小于结论量级；不建模 ETF 溢价/汇率/申赎。

输出：reports/idle_cash_etf_20261205.json 与 .md
"""
from __future__ import annotations
import json, pickle
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
NAV = ROOT / "reports" / "v7_nav.json"
ALT = ROOT / "data" / "etf" / "cash_alt.pkl"
BASE = ROOT / "reports" / "v7_base_latest.json"
OUT_J = ROOT / "reports" / "idle_cash_etf_20261205.json"
OUT_M = ROOT / "reports" / "idle_cash_etf_20261205.md"


def stats(rets: np.ndarray) -> dict:
    nav = np.cumprod(1 + rets)
    peak = np.maximum.accumulate(nav)
    mdd = float(((peak - nav) / peak).max() * 100)
    n_days = len(rets)
    ann = float((nav[-1] ** (252 / n_days) - 1) * 100)
    return {"cum": round(float(nav[-1] - 1) * 100, 2), "mdd": round(mdd, 2),
            "ann": round(ann, 2), "calmar": round(ann / mdd, 2) if mdd > 0 else None,
            "worst_day": round(float(rets.min()) * 100, 2),
            "vol": round(float(rets.std() * np.sqrt(252)) * 100, 2)}


def daily_returns(px: dict, days: list[str]) -> np.ndarray:
    out = np.zeros(len(days))
    prev = None
    for i, day in enumerate(days):
        cur = px.get(day)
        out[i] = 0.0 if (cur is None or prev is None) else cur / prev - 1
        if cur is not None:
            prev = cur
    return out


def main() -> int:
    nav = json.loads(NAV.read_text(encoding="utf-8"))
    days, navx = nav["days"], np.array(nav["nav"], dtype=float)
    rs = np.concatenate([[0.0], np.diff(navx) / navx[:-1]])
    alt = pickle.loads(ALT.read_bytes())
    base = json.loads(BASE.read_text(encoding="utf-8"))
    trades = base["trades"]

    hold = set()
    for t in trades:
        a, b = str(t["d"]), str(t["x"])
        for d in days:
            if a <= d <= b:
                hold.add(d)
    flat = np.array([d not in hold for d in days])
    print(f"交易日 {len(days)} | 持仓日 {len(hold)} | 空仓日 {int(flat.sum())} ({flat.mean()*100:.1f}%)")

    rows = [{"name": "现金（现行）", "code": "-", **stats(np.where(flat, 0.0, rs))}]
    for code, d in alt.items():
        re_ = daily_returns(d["close"], days)
        r = np.where(flat, re_, rs)
        s = stats(r)
        corr = float(np.corrcoef(re_[flat], rs[flat])[0, 1]) if flat.sum() > 30 else float("nan")
        rows.append({"name": d["name"], "code": code, "corr_with_strategy": round(corr, 3),
                     "etf_standalone_cum": round(float(np.prod(1 + re_[flat]) - 1) * 100, 2), **s})
    for code, d in alt.items():
        rows.append({"name": d["name"] + "·全期持有对照", "code": code,
                     **stats(daily_returns(d["close"], days))})

    md = ["# 空仓资金利用测试：空仓日改持 ETF vs 现金", "",
          "> 口径：策略日频净值来自 reports/v7_nav.json（现行基准 93 笔 / 尾盘 0.95 / 次日开盘买卖）。",
          f"> 交易日 **{len(days)}** 天，持仓日 **{len(hold)}** 天，空仓日 **{int(flat.sum())}** 天（**{flat.mean()*100:.1f}%**）。",
          "> 空仓日改吃 ETF 收盘价日收益（close-to-close 近似）；不建模溢价率/汇率/申赎/限购。", "",
          "| 空仓资金去处 | 组合累计 | 组合回撤 | 年化 | Calmar | 最差单日 | 年化波动 | 空仓期 ETF 自身累计 | 与策略相关性 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        md.append("| " + r["name"] + " | "
                  + format(r["cum"], "+.1f") + "% | "
                  + format(r["mdd"], ".2f") + "% | "
                  + format(r["ann"], "+.1f") + "% | "
                  + str(r.get("calmar", "—")) + " | "
                  + format(r["worst_day"], ".2f") + "% | "
                  + format(r["vol"], ".1f") + "% | "
                  + (format(r.get("etf_standalone_cum", 0), "+.1f") + "%" if "etf_standalone_cum" in r else "—") + " | "
                  + str(r.get("corr_with_strategy", "—")) + " |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    OUT_M.write_text("\n".join(md), encoding="utf-8")
    OUT_J.write_text(json.dumps({"n_days": len(days), "n_hold": len(hold),
                                 "flat_pct": round(flat.mean() * 100, 1), "rows": rows},
                                ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['name']}: cum={r['cum']}% mdd={r['mdd']}% ann={r['ann']}% calmar={r.get('calmar')} "
              f"corr={r.get('corr_with_strategy')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
