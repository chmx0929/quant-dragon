# -*- coding: utf-8 -*-
"""Ridge+HGB 双模型集成的种子稳健性检验。

背景：在扩展因子集上，Ridge+HGB 横截面 rank 等权跑到 +129.99%/回撤 17.69%，
高于现有 13 维单 Ridge（+124.18%/21.52%）。但这是在看过多个方案后选出来的，
存在选择偏差；且 HGB 有随机性。本脚本固定 Ridge，换 HGB 种子（7/11/23/31），
看集成收益是否稳定，避免「挑到一颗好种子」就上线。

运行：python scripts/ensemble_stability.py
产物：artifacts/ensemble_stability.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import FOLDS, load_panel
from scripts.model_zoo import rank01, summarize, train_predict
from scripts.portfolio_opt import topn_signals
import scripts.excess_model as EM

FEATURES = EM.FEATURES_EXT
SEEDS = (7, 11, 23, 31)


def main() -> int:
    print("[1/3] 加载扩展因子面板…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, idxmap, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选 / "
          f"{len(FEATURES)} 特征", flush=True)
    print("[2/3] 换 HGB 种子重训…", flush=True)
    results = []
    for seed in SEEDS:
        scores, keys = train_predict(rows, days, FEATURES, ext=True, seed=seed)
        ens = {k: (rank01(scores["ridge"][k]) + rank01(scores["hgb"][k])) / 2 for k in keys}
        sig = topn_signals(rows, keys, ens, 1)
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                   max_positions=3, per_theme=1))
        folds = []
        for fname, _tr, te_start, te_end in FOLDS:
            kk = [k for k in keys if te_start <= days[k] <= te_end]
            o2 = simulate(days, mkt, topn_signals(rows, kk, ens, 1),
                          ShortConfig(hold_days=3, capital=1_000_000,
                                      max_positions=3, per_theme=1))
            folds.append({"fold": fname, "total": round(o2["return_pct"], 2),
                          "mdd": round(o2["max_drawdown_pct"], 2), "n": o2["n_trades"]})
        r = {"seed": seed, **summarize(out, keys), "folds": folds}
        results.append(r)
        print(f"      seed={seed}: {r['total']:+.2f}% / MDD {r['mdd']:.2f}% "
              f"/ Sharpe {r['sharpe']} / {r['n']} 笔", flush=True)
    totals = [r["total"] for r in results]
    import statistics
    summary = {"mean": round(statistics.fmean(totals), 2),
               "std": round(statistics.stdev(totals), 2) if len(totals) > 1 else 0,
               "min": min(totals), "max": max(totals)}
    print("[3/3] 汇总:", json.dumps(summary, ensure_ascii=False), flush=True)
    out = ROOT / "artifacts" / "ensemble_stability.json"
    out.write_text(json.dumps({"features": len(FEATURES), "seeds": SEEDS,
                               "results": results, "summary": summary},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
