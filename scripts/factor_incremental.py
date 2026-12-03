# -*- coding: utf-8 -*-
"""晋级前的组合层增量检验：base(13) vs base+新因子，同一套三折/撮合/持仓规则。

为什么不能只看 IC
------------------
IC 显著只说明「横截面排序有一点信息」，不等于「按这套 Top1 + 3 日持有 + 真实费率
能赚钱」。一个 IC 0.04 的因子可能因为换手高、集中在少数股票上，组合层反而变差。
本脚本用与 `factor_ablation.py` 相同的 `train_ridge` / `simulate`，只改特征集，
把「因子有效性」推进到「组合层增量」。

运行：
    python scripts/factor_incremental.py
产物：
    artifacts/factor_incremental.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate
import scripts.excess_model as EM
from scripts.backtest_report import FOLDS, load_panel
from scripts.factor_ablation import summarize, train_ridge
from scripts.portfolio_opt import topn_signals

VARIANTS = {
    "base13（生产）": EM.FEATURES_PROD,
    "base+profit_yoy": EM.FEATURES_PROD + ("profit_yoy",),
    "base+profit+revenue": EM.FEATURES_PROD + ("profit_yoy", "revenue_yoy"),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="起始交易日；建议与行情缓存对齐")
    ap.add_argument("--end", default=None, help="结束交易日；建议与行情缓存对齐")
    a = ap.parse_args()
    print("[1/3] 加载面板（含候选因子）…", flush=True)
    aux = EM.load_ext_aux(with_alt=True)
    days, mkt, _idxmap, rows = load_panel(start=a.start, end=a.end, aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)

    print("[2/3] 逐组训练 + 模拟…", flush=True)
    out = []
    for label, feats in VARIANTS.items():
        scores, keys = train_ridge(rows, days, feats)
        sig = topn_signals(rows, keys, scores, 1)
        res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                   max_positions=3, per_theme=1))
        rec = {"variant": label, "n_features": len(feats), **summarize(res, keys)}
        folds = []
        for fname, _tr, te_start, te_end in FOLDS:
            kk = [k for k in keys if te_start <= days[k] <= te_end]
            r2 = simulate(days, mkt, topn_signals(rows, kk, scores, 1),
                          ShortConfig(hold_days=3, capital=1_000_000,
                                      max_positions=3, per_theme=1))
            folds.append({"fold": fname, "total": round(r2["return_pct"], 2),
                          "mdd": round(r2["max_drawdown_pct"], 2)})
        rec["folds"] = folds
        rec["delta_total"] = round(rec["total"] - (out[0]["total"] if out else rec["total"]), 2)
        out.append(rec)
        print(f"      {label:22s} {rec['total']:>+8.2f}% / MDD {rec['mdd']:5.2f}% "
              f"/ Sharpe {rec['sharpe']} / 2026 {folds[-1]['total']:+.1f}%", flush=True)

    p = ROOT / "artifacts" / "factor_incremental.json"
    p.write_text(json.dumps({"variants": out}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
