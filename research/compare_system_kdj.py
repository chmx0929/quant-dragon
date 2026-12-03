# -*- coding: utf-8 -*-
"""同口径对比：系统 Ridge Top1/3日/3仓 vs KDJ+MACD 共振。

两边统一：
- T 日收盘出信号，T+1 开盘买入，T+3 开盘卖出
- 个股收益为复权 open→open
- 基准为上证 000001.SH 同日期 close→close
- 系统侧同时给“毛收益”（不计费用）和“净收益”（计费用/滑点）
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.excess_model as EM
from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import load_panel
from scripts.factor_ablation import train_ridge
from scripts.portfolio_opt import topn_signals

KDJ = ROOT / "artifacts" / "kdj_macd_resonance.json"


def st(vals):
    if not vals:
        return {"n": 0}
    a = np.asarray(vals, dtype=float)
    return {"n": len(a), "win": round(float((a > 0).mean()) * 100, 1),
            "mean": round(float(a.mean()) * 100, 2),
            "median": round(float(np.median(a)) * 100, 2)}


def main() -> int:
    aux = EM.load_ext_aux()
    days, mkt, idxmap, rows = load_panel(start="20220104", end="20261112", aux=aux)
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)
    sig = topn_signals(rows, keys, scores, 1)
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                               max_positions=3, per_theme=1),
                   start=min(keys), end=max(keys) + 4)
    def agg(ts):
        gross, net, ex_g, ex_n = [], [], [], []
        for t in ts:
            e, x = t["entry_date"], t["exit_date"]
            if e not in idxmap or x not in idxmap:
                continue
            b = float(idxmap[x]["close"]) / float(idxmap[e]["close"]) - 1
            g = t["exit_price"] / t["entry_price"] - 1
            gross.append(g); net.append(t["ret"])
            ex_g.append(g - b); ex_n.append(t["ret"] - b)
        if not gross:
            return {"n": 0}
        return {"period": [ts[0]["entry_date"], ts[-1]["exit_date"]],
                "n": len(gross), **st(gross),
                "excess_mean": round(float(np.mean(ex_g)) * 100, 2),
                "excess_win": round(float((np.asarray(ex_g) > 0).mean()) * 100, 1),
                "net_mean": round(float(np.mean(net)) * 100, 2),
                "net_excess_mean": round(float(np.mean(ex_n)) * 100, 2)}

    trades = [t for t in res["trades"] if t["entry_date"] >= "20250101"]
    kdj = json.loads(KDJ.read_text(encoding="utf-8"))
    y26 = [t for t in trades if t["entry_date"] >= "20260101"]
    y25 = [t for t in trades if t["entry_date"] < "20260101"]
    out = {
        "system_all_2025": agg(trades),
        "system_2026": agg(y26),
        "system_2025": agg(y25),
        "kdj_all_2025": kdj["by_horizon_2025"]["3"],
        "kdj_multi_2025": kdj["multi_by_horizon_2025"]["3"],
        "kdj_all_2026": kdj["by_year_3d"]["2026"],
        "kdj_multi_2026": kdj["multi_by_year_3d"]["2026"],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    p = ROOT / "artifacts" / "system_vs_kdj_3d.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
