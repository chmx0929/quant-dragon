#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""执行口径对比：止损 / 退出时点 / range / mom20 对当前 Ridge Top1 的影响。

只跑一次 load_panel + train_ridge，然后复用同一批 scores 模拟 16 组。
产物：artifacts/execution_variants.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.excess_model as EM  # noqa: E402
from config.strategy import MAX_MOM20_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from scripts.backtest_report import load_panel  # noqa: E402
from scripts.factor_ablation import train_ridge  # noqa: E402
from scripts.portfolio_opt import topn_signals  # noqa: E402


def _cagr(dates, curve):
    if len(curve) < 2 or curve[0] <= 0:
        return None
    n = len(curve)
    return round(((curve[-1] / curve[0]) ** (252 / n) - 1) * 100, 2)


def _mdd(curve):
    peak, dd = -1e9, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    return round(dd * 100, 2)


def main() -> int:
    print("[1/2] load panel + train Ridge once…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, idxmap, rows = load_panel(start="20220104", end="20261112", aux=aux)
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)
    keys = sorted(keys)
    print(f"      keys={len(keys)} rows={sum(len(v) for v in rows.values())}", flush=True)

    base_rows = {k: rows[k] for k in keys}
    base_scores = {k: scores[k] for k in keys}
    mom_rows = {}
    mom_scores = {}
    for k in keys:
        pairs = [(r, s) for r, s in zip(base_rows[k], base_scores[k])
                 if r.get("mom20") is None or float(r["mom20"]) <= MAX_MOM20_PCT]
        if not pairs:
            continue
        mom_rows[k] = [p[0] for p in pairs]
        mom_scores[k] = [p[1] for p in pairs]

    variants = []
    print("[2/2] simulate variants…", flush=True)
    for use_mom in (False, True):
        rr = mom_rows if use_mom else base_rows
        ss = mom_scores if use_mom else base_scores
        kk = sorted(rr)
        for skip_range in (True, False):
            sig = topn_signals(rr, kk, ss, 1, skip_range=skip_range)
            for stop in (0.0, 8.0):
                for exit_mode in ("open", "close"):
                    cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3,
                                      per_theme=1, stop_pct=stop, exit_mode=exit_mode)
                    res = simulate(days, mkt, sig, cfg, start=min(kk), end=max(kk) + 4)
                    curve = res["equity_curve"]
                    variants.append({
                        "mom20": use_mom, "skip_range": skip_range, "stop_pct": stop,
                        "exit_mode": exit_mode, "n": res["n_trades"],
                        "total": res["return_pct"], "cagr": _cagr(days, curve),
                        "mdd": _mdd(curve), "win": res["win_pct"],
                        "mean": res["mean_trade_pct"],
                    })
                    print(f"      mom20={use_mom} skip={skip_range} stop={stop} exit={exit_mode}: "
                          f"{res['return_pct']:+.2f}% / MDD {variants[-1]['mdd']:.2f}% / "
                          f"{res['n_trades']}笔", flush=True)

    out = ROOT / "artifacts" / "execution_variants.json"
    out.write_text(json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"),
                               "period": [days[min(keys)], days[min(max(keys) + 4, len(days) - 1)]],
                               "variants": variants}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("→", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
