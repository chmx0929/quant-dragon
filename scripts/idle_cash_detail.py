# -*- coding: utf-8 -*-
"""空仓资金利用：情景细化（分年 / 溢价与摩擦敏感性 / 半仓纳指）。"""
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
    years = sorted({d[:4] for d in days})

    def metrics(r):
        nv = np.cumprod(1 + r); pk = np.maximum.accumulate(nv)
        mdd = float(((pk - nv) / pk).max() * 100)
        ann = float((nv[-1] ** (252 / len(r)) - 1) * 100)
        return nv, mdd, ann

    scen = {}
    scen["现金"] = np.where(flat, 0.0, rs)
    for code, tag in (("511010.SH", "国债ETF"), ("511880.SH", "货币ETF"), ("513300.SH", "纳指100ETF")):
        re_ = daily(alt[code]["close"], days)
        scen[tag] = np.where(flat, re_, rs)
        scen[tag + "·半仓"] = np.where(flat, 0.5 * re_, rs)
    # 摩擦敏感性：每次空仓->持仓切换视为一次 ETF 往返，扣 0.2%/次（价差+冲击）
    re_n = daily(alt["513300.SH"]["close"], days)
    switches = int(((~flat[1:]) & flat[:-1]).sum() + ((~flat[1:]) & flat[:-1]).sum())
    twice = int(((~flat[1:]) & flat[:-1]).sum())
    scen["纳指100ETF·扣摩擦"] = np.where(flat, re_n, rs).copy()
    for i in range(1, len(days)):
        if flat[i - 1] and not flat[i]:
            scen["纳指100ETF·扣摩擦"][i] -= 0.002
        if not flat[i - 1] and flat[i]:
            scen["纳指100ETF·扣摩擦"][i] -= 0.002
    print("空仓<->持仓切换次数:", twice)

    rows = []
    for name, r in scen.items():
        nv, mdd, ann = metrics(r)
        yr = {}
        for y in years:
            m = np.array([d[:4] == y for d in days])
            yr[y] = round(float(np.prod(1 + r[m]) - 1) * 100, 1)
        rows.append({"name": name, "cum": round(float(nv[-1] - 1) * 100, 2),
                     "mdd": round(mdd, 2), "ann": round(ann, 2),
                     "calmar": round(ann / mdd, 2) if mdd > 0 else None, "by_year": yr})
    md = ["# 空仓资金利用（细化）：分年 + 摩擦 + 半仓", "",
          "> 空仓日 = 当日无持仓；纳指 ETF 为 513300.SH（纳指100，华夏），国债 511010、货币 511880。",
          "> 摩擦情景＝每次「空仓↔持仓」切换扣 0.2%（价差/冲击），共 " + str(twice) + " 次。", "",
          "| 情景 | 累计 | 回撤 | 年化 | Calmar | 2022 | 2023 | 2024 | 2025 | 2026 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        y = r["by_year"]
        md.append("| " + r["name"] + " | " + format(r["cum"], "+.1f") + "% | " + format(r["mdd"], ".2f") + "% | "
                  + format(r["ann"], "+.1f") + "% | " + str(r["calmar"]) + " | "
                  + " | ".join(format(y.get(yy, 0), "+.1f") for yy in years) + " |")
    md += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    (ROOT / "reports" / "idle_cash_detail_20261205.md").write_text("\n".join(md), encoding="utf-8")
    (ROOT / "reports" / "idle_cash_detail_20261205.json").write_text(
        json.dumps({"switches": twice, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['name']}: cum={r['cum']}% mdd={r['mdd']}% ann={r['ann']}% calmar={r['calmar']} 分年={r['by_year']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
