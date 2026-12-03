# -*- coding: utf-8 -*-
"""因子分组消融：13 维基础上逐组加入，找出「降回撤」与「拖累收益」的来源。

背景：把 11 个扩展因子整包加入后，总收益从 +124% 降到 +65%、回撤从 21.5% 降到 16.8%。
整包上无法判断功劳归属。本脚本按来源分组（估值/资金流/财务/行业/量价）分别加入，
用同一套 purged 三折 + 真实撮合比较，回答「哪一组值得留」。

★ 2026-11-12：分组改为从 `quant/factors/spec.py` 推导，标签里的维度用 `len()` 生成。
  此前手写「all36」与实际的 37 维不符：`net_inflow_5d` 进了 FEATURES_V2 却漏在
  分组字典外，消融表把它算进总量、却从未单独归因。

运行：python scripts/factor_ablation.py
产物：artifacts/factor_ablation.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import FOLDS, load_panel
from scripts.portfolio_opt import topn_signals
import scripts.excess_model as EM

G = EM.FACTOR_GROUPS
BASE = G["base"]
# ★ 标签里的维度由 `len()` 生成（2026-11-12）：手写「all36」曾与实际的 37 维不符，
#   因为 `net_inflow_5d` 加进了 FEATURES_V2 却漏在分组字典外，消融表把它算了进去
#   却从未单独归因。现在分组由 `quant/factors/spec.py` 推导，标签也跟随实际维度。
VARIANTS = {
    "base13": BASE,
    "base+value": BASE + G["value"],
    "base+flow": BASE + G["flow"],
    "base+fin": BASE + G["fin"],
    "base+ind": BASE + G["ind"],
    "base+price": BASE + G["price"],
    f"all{len(EM.FEATURES_EXT)}（+估值/资金流/财务/行业）": EM.FEATURES_EXT,
    f"all{len(EM.FEATURES_V2)}（+量价扩展）": EM.FEATURES_V2,
}


def train_ridge(rows, days, features):
    scores, keys = {}, []
    for _fname, tr_end, te_start, te_end in FOLDS:
        train = [k for k in rows if days[k] <= tr_end and days[k + 3] < te_start]
        test = [k for k in rows if te_start <= days[k] <= te_end]
        if len(train) < 50 or not test:
            continue
        X = np.asarray([[EM._num(r[f]) for f in features] for k in train for r in rows[k]])
        y = np.asarray([r["excess"] for k in train for r in rows[k]])
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                              Ridge(alpha=100.0)).fit(X, y)
        for k in test:
            Xt = np.asarray([[EM._num(r[f]) for f in features] for r in rows[k]])
            scores[k] = model.predict(Xt)
        keys.extend(test)
    return scores, keys


def summarize(out, keys):
    curve = out["equity_curve"]
    lo, hi = min(keys), max(keys)
    seg = curve[lo:hi + 1]
    rets = [seg[i] / seg[i - 1] - 1 for i in range(1, len(seg)) if seg[i - 1] > 0]
    n = len(rets)
    ann = (seg[-1] / seg[0]) ** (252 / n) - 1 if n and seg[0] > 0 else 0
    vol = statistics.stdev(rets) * math.sqrt(252) if n > 1 else 0
    return {"total": round(out["return_pct"], 2), "mdd": round(out["max_drawdown_pct"], 2),
            "ann": round(ann * 100, 2),
            "sharpe": round((statistics.fmean(rets) * 252 - 0.02) / vol, 2) if vol else None,
            "calmar": round(ann * 100 / out["max_drawdown_pct"], 2) if out["max_drawdown_pct"] else None,
            "n": out["n_trades"], "win": out["win_pct"]}


def main() -> int:
    print("[1/3] 加载 v2 面板…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, idxmap, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)
    print("[2/3] 分组消融…", flush=True)
    results = []
    for label, feats in VARIANTS.items():
        scores, keys = train_ridge(rows, days, feats)
        sig = topn_signals(rows, keys, scores, 1)
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                   max_positions=3, per_theme=1))
        r = {"variant": label, "n_features": len(feats), **summarize(out, keys)}
        # 分折
        folds = []
        for fname, _tr, te_start, te_end in FOLDS:
            kk = [k for k in keys if te_start <= days[k] <= te_end]
            o2 = simulate(days, mkt, topn_signals(rows, kk, scores, 1),
                          ShortConfig(hold_days=3, capital=1_000_000,
                                      max_positions=3, per_theme=1))
            folds.append({"fold": fname, "total": round(o2["return_pct"], 2),
                          "mdd": round(o2["max_drawdown_pct"], 2)})
        r["folds"] = folds
        results.append(r)
        print(f"      {label:34s} {r['total']:>+8.2f}% / MDD {r['mdd']:5.2f}% "
              f"/ Sharpe {r['sharpe']} / 2026 {folds[-1]['total']:+.1f}%", flush=True)
    out = ROOT / "artifacts" / "factor_ablation.json"
    out.write_text(json.dumps({"groups": {k: len(v) for k, v in G.items()},
                               "results": results}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
