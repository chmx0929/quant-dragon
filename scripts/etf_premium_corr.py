# -*- coding: utf-8 -*-
"""纳指 ETF 溢价率与相关性检验。

1) 溢价率：price(收盘) / 单位净值(NAV) - 1，用 Tushare fund_nav（QDII 净值 T+1 公布，近似）。
2) 相关性：ETF 日收益 vs 策略持仓日收益 vs 策略空仓日（应为 0）。
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ALT = ROOT / "data" / "etf" / "cash_alt.pkl"
NAV = ROOT / "reports" / "v7_nav.json"
BASE = ROOT / "reports" / "v7_base_latest.json"


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    alt = pickle.loads(ALT.read_bytes())
    nav = json.loads(NAV.read_text(encoding="utf-8"))
    days, navx = nav["days"], np.array(nav["nav"], dtype=float)
    rs = np.concatenate([[0.0], np.diff(navx) / navx[:-1]])
    pos = np.zeros(len(days), dtype=bool)
    for t in json.loads(BASE.read_text(encoding="utf-8"))["trades"]:
        for i, d in enumerate(days):
            if str(t["d"]) <= d <= str(t["x"]):
                pos[i] = True

    out = {"premium": {}, "corr": {}}
    for code in ("513300.SH", "159509.SZ", "513100.SH"):
        px = alt[code]["close"]
        try:
            df = pro.fund_nav(ts_code=code, start_date="20220101", end_date="20261231")
            navd = {str(r["nav_date"]): float(r["unit_nav"]) for _, r in df.iterrows()
                    if r.get("unit_nav")}
        except Exception as exc:
            print(code, "fund_nav 失败", type(exc).__name__, exc)
            navd = {}
        prem = []
        for d in days:
            p, n = px.get(d), navd.get(d)
            if p and n:
                prem.append((p / n - 1) * 100)
        if prem:
            arr = np.array(prem)
            out["premium"][code] = {"n": len(arr), "mean_pct": round(float(arr.mean()), 2),
                                    "median_pct": round(float(np.median(arr)), 2),
                                    "p05": round(float(np.percentile(arr, 5)), 2),
                                    "p95": round(float(np.percentile(arr, 95)), 2),
                                    "max_pct": round(float(arr.max()), 2), "min_pct": round(float(arr.min()), 2)}
            print(code, "溢价率%", out["premium"][code])
        # 相关性
        re_ = np.zeros(len(days)); prev = None
        for i, d in enumerate(days):
            cur = px.get(d)
            re_[i] = 0.0 if (cur is None or prev is None) else cur / prev - 1
            if cur is not None:
                prev = cur
        valid = np.array([px.get(d) is not None for d in days])
        c_all = float(np.corrcoef(re_[valid], rs[valid])[0, 1]) if valid.sum() > 50 else float("nan")
        c_pos = float(np.corrcoef(re_[valid & pos], rs[valid & pos])[0, 1]) if (valid & pos).sum() > 50 else float("nan")
        out["corr"][code] = {"all": round(c_all, 3), "position_days": round(c_pos, 3),
                             "n_days": int(valid.sum())}
        print(code, "相关性 all/position:", out["corr"][code])
    (ROOT / "reports" / "etf_premium_corr_20261205.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
