# -*- coding: utf-8 -*-
"""空仓资金：国债类 ETF 对比（511010 / 511090 / 511260 / 511880 / 现金）。

注意：511090 上市 2023-06-13，之前无数据 ⇒ 该区间按现金处理（与基准一致），并单独给「2023-06 起」子区间对比。
"""
from __future__ import annotations
import json, pickle
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
NAV = ROOT / "reports" / "v7_nav.json"
ALT = ROOT / "data" / "etf" / "cash_alt.pkl"
BASE = ROOT / "reports" / "v7_base_latest.json"


def daily(px, days):
    out = np.zeros(len(days)); prev = None
    for i, d in enumerate(days):
        cur = px.get(d)
        out[i] = 0.0 if (cur is None or prev is None) else cur / prev - 1
        if cur is not None:
            prev = cur
    return out


def metrics(r):
    nv = np.cumprod(1 + r); pk = np.maximum.accumulate(nv)
    mdd = float(((pk - nv) / pk).max() * 100)
    ann = float((nv[-1] ** (252 / len(r)) - 1) * 100)
    return {"cum": round(float(nv[-1] - 1) * 100, 2), "mdd": round(mdd, 2), "ann": round(ann, 2),
            "calmar": round(ann / mdd, 2) if mdd > 0 else None,
            "worst_day": round(float(r.min()) * 100, 2), "vol": round(float(r.std() * np.sqrt(252)) * 100, 2)}


def main() -> int:
    nav = json.loads(NAV.read_text(encoding="utf-8"))
    days, navx = nav["days"], np.array(nav["nav"], dtype=float)
    rs = np.concatenate([[0.0], np.diff(navx) / navx[:-1]])
    alt = pickle.loads(ALT.read_bytes())
    hold = set()
    for t in json.loads(BASE.read_text(encoding="utf-8"))["trades"]:
        for d in days:
            if str(t["d"]) <= d <= str(t["x"]):
                hold.add(d)
    flat = np.array([d not in hold for d in days])
    names = {"511010.SH": "5年国债ETF 511010", "511090.SH": "30年国债ETF 511090",
             "511260.SH": "10年国债ETF 511260", "511880.SH": "货币ETF 511880"}
    out = {}
    for code, nm in names.items():
        re_ = daily(alt[code]["close"], days)
        r = np.where(flat, re_, rs)
        m = metrics(r)
        m["etf_only"] = metrics(re_)
        m["available_days"] = int(sum(1 for d in days if alt[code]["close"].get(d)))
        # 子区间：仅 511090 有数据的日子（2023-06-13 之后）
        sub = np.array([d >= "20230613" for d in days])
        m["sub_2023_06_on"] = metrics(r[sub])
        out[nm] = m
        print(f"{nm}: 全期 cum={m['cum']}% mdd={m['mdd']}% ann={m['ann']}% calmar={m['calmar']} "
              f"vol={m['vol']}% | ETF自身 cum={m['etf_only']['cum']}% mdd={m['etf_only']['mdd']}% "
              f"| 2023-06起 cum={m['sub_2023_06_on']['cum']}% mdd={m['sub_2023_06_on']['mdd']}%")
    (ROOT / "reports" / "idle_bond_etf_20261205.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    md = ["# 空仓资金：国债类 ETF 对比（511010 / 511090 / 511260 / 511880）", "",
          "> 空仓日占 65.9%（763/1157 天）；空仓日改吃对应 ETF 日收益，持仓日仍用策略收益。",
          "> 511090（30 年国债 ETF）2023-06-13 才上市，之前按现金处理；另给「2023-06 起」子区间。", "",
          "| ETF | 组合累计（全期） | 回撤 | 年化 | Calmar | 年化波动 | 组合最差单日 | ETF 自身累计 | ETF 自身回撤 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for nm, m in out.items():
        md.append(f"| {nm} | {m['cum']:+.1f}% | {m['mdd']:.2f}% | {m['ann']:+.1f}% | {m['calmar']} | "
                  f"{m['vol']:.1f}% | {m['worst_day']:.2f}% | {m['etf_only']['cum']:+.1f}% | {m['etf_only']['mdd']:.2f}% |")
    md += ["", "## 子区间（2023-06-13 起，全部 ETF 都有数据）", "",
           "| ETF | 组合累计 | 回撤 |", "|---|---:|---:|"]
    for nm, m in out.items():
        md.append(f"| {nm} | {m['sub_2023_06_on']['cum']:+.1f}% | {m['sub_2023_06_on']['mdd']:.2f}% |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    (ROOT / "reports" / "idle_bond_etf_20261205.md").write_text("\n".join(md), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
