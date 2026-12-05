# -*- coding: utf-8 -*-
"""国债 ETF 风险细节：自身回撤区间、与策略相关性、最差单日、2022-2026 年度收益。"""
from __future__ import annotations
import json, pickle
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
NAV = ROOT / "reports" / "v7_nav.json"
ALT = ROOT / "data" / "etf" / "cash_alt.pkl"
BASE = ROOT / "reports" / "v7_base_latest.json"


def main() -> int:
    nav = json.loads(NAV.read_text(encoding="utf-8"))
    days, navx = nav["days"], np.array(nav["nav"], dtype=float)
    rs = np.concatenate([[0.0], np.diff(navx) / navx[:-1]])
    alt = pickle.loads(ALT.read_bytes())
    pos = np.zeros(len(days), dtype=bool)
    for t in json.loads(BASE.read_text(encoding="utf-8"))["trades"]:
        for i, d in enumerate(days):
            if str(t["d"]) <= d <= str(t["x"]):
                pos[i] = True
    for code, nm in (("511010.SH", "5年国债 511010"), ("511090.SH", "30年国债 511090"),
                     ("511260.SH", "10年国债 511260")):
        px = alt[code]["close"]
        re_ = np.zeros(len(days)); prev = None
        for i, d in enumerate(days):
            cur = px.get(d)
            re_[i] = 0.0 if (cur is None or prev is None) else cur / prev - 1
            if cur is not None:
                prev = cur
        nv = np.cumprod(1 + re_); pk = np.maximum.accumulate(nv)
        dd = (nv - pk) / pk
        i_trough = int(np.argmin(dd))
        # 找回撤起点
        i_peak = int(np.argmax(nv[:i_trough + 1])) if i_trough > 0 else 0
        yr = {}
        for y in sorted({d[:4] for d in days}):
            m = np.array([d[:4] == y for d in days])
            if m.sum():
                yr[y] = round(float(np.prod(1 + re_[m]) - 1) * 100, 2)
        c_pos = float(np.corrcoef(re_[pos], rs[pos])[0, 1]) if pos.sum() > 30 else float("nan")
        valid = np.array([px.get(d) is not None for d in days])
        print(f"{nm}: 自身回撤 {dd.min()*100:.2f}% 区间 {days[i_peak]}→{days[i_trough]} | "
              f"最差单日 {re_.min()*100:.2f}% | 相关性(持仓日) {c_pos:+.3f} | 年度 {yr}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
