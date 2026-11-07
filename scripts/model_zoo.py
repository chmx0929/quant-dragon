# -*- coding: utf-8 -*-
"""机构式多模型集成：GBDT 家族 + 线性 + Bagging，横截面 rank 平均。

为什么这样做
------------
单押 Ridge 不是机构常态。公开资料里，日频截面选股常见做法是
「多类模型各自打分 → 横截面标准化/排序 → 等权或 IC 加权合成」，
用模型间的低相关来降低单模型失效风险。本脚本把这条经验落到本项目：

- 线性：Ridge(alpha=100)（现有生产模型）
- GBDT：LightGBM、HistGradientBoosting（不同实现/不同分裂策略）
- Bagging：ExtraTrees（对噪声与异常值更稳健）
- 合成：每日横截面 rank(0~1) 等权平均；另测时间衰减样本权重（半衰期 120 日）
- 验证：与生产完全一致的 purged 三折 + 真实撮合 + 排除震荡 + 每日 Top1

运行：python scripts/model_zoo.py
产物：artifacts/model_zoo.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import argparse
import numpy as np
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from lightgbm import LGBMRegressor

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import FOLDS, load_panel
from scripts.portfolio_opt import topn_signals
import scripts.excess_model as EM

FEATURES = EM.FEATURES_PROD


def make_models(ext=False, seed=7):
    return {
        "ridge": EM._ridge_pipeline(ext),
        "lgbm": LGBMRegressor(n_estimators=120, learning_rate=0.03, num_leaves=15,
                              min_child_samples=50, reg_lambda=5.0, subsample=0.8,
                              colsample_bytree=0.8, random_state=seed, n_jobs=2, verbosity=-1),
        "hgb": HistGradientBoostingRegressor(max_iter=150, learning_rate=0.04,
                                             max_leaf_nodes=15, min_samples_leaf=50,
                                             l2_regularization=5.0, random_state=seed),
        "et": ExtraTreesRegressor(n_estimators=300, min_samples_leaf=50,
                                  max_features=0.7, n_jobs=2, random_state=seed),
    }


def rank01(a):
    a = np.asarray(a, dtype=float)
    if len(a) <= 1:
        return np.full(len(a), 0.5)
    order = np.argsort(np.argsort(a))
    return order / (len(a) - 1)


def train_predict(rows, days, features, use_decay=False, half_life=120, ext=False, seed=7):
    """三折 purged 训练；返回每个模型与集成的逐日预测分。"""
    scores = {k: {} for k in ("ridge", "lgbm", "hgb", "et", "rank_ens", "rank_ens_decay")}
    keys = []
    for fname, tr_end, te_start, te_end in FOLDS:
        train = [k for k in rows if days[k] <= tr_end and days[k + 3] < te_start]
        test = [k for k in rows if te_start <= days[k] <= te_end]
        if len(train) < 50 or not test:
            continue
        fv = EM._num if ext else EM._safe
        Xtr = np.asarray([[fv(r[f]) for f in features] for k in train for r in rows[k]])
        ytr = np.asarray([r["excess"] for k in train for r in rows[k]])
        # 时间衰减：越近的样本权重越高（按信号日在训练集中的序号）
        w = None
        if use_decay:
            idx = [days[k] for k in train for _ in rows[k]]
            order = {d: i for i, d in enumerate(sorted(set(idx)))}
            pos = np.asarray([order[d] for d in idx], dtype=float)
            w = 0.5 ** ((pos.max() - pos) / half_life)
        models = make_models(ext, seed)
        for name, model in models.items():
            if name == "ridge":
                model.fit(Xtr, ytr, ridge__sample_weight=w)
            else:
                model.fit(Xtr, ytr, sample_weight=w)
            for k in test:
                X = np.asarray([[fv(r[f]) for f in features] for r in rows[k]])
                scores[name][k] = np.asarray(model.predict(X), dtype=float)
        # 等权 rank 集成（每折内独立，避免跨折分布差异）
        for k in test:
            scores["rank_ens"][k] = np.mean(
                [rank01(scores[m][k]) for m in ("ridge", "lgbm", "hgb", "et")], axis=0)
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
            "n": out["n_trades"], "win": out["win_pct"], "mean": out["mean_trade_pct"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--feature-set", choices=("prod","ext","v2","sel"), default="prod")
    a = ap.parse_args()
    features = {"prod": EM.FEATURES_PROD, "ext": EM.FEATURES_EXT,
                "v2": EM.FEATURES_V2, "sel": EM.FEATURES_SEL}[a.feature_set]
    ext = a.feature_set != "prod"
    print("[1/4] 加载面板…", flush=True)
    aux = EM.load_ext_aux() if ext else None
    days, mkt, idxmap, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选 / {len(features)} 特征", flush=True)
    print("[2/4] 三折训练四模型 + rank 集成…", flush=True)
    scores, keys = train_predict(rows, days, features, use_decay=False, ext=ext)
    print("[3/4] 时间衰减权重变体…", flush=True)
    scores_d, keys_d = train_predict(rows, days, features, use_decay=True, ext=ext)
    for k, v in scores_d["rank_ens"].items():
        scores["rank_ens_decay"][k] = v
    if keys_d:
        keys = sorted(set(keys) | set(keys_d))

    print("[4/4] 真实撮合对比…", flush=True)

    def ens(a, b):
        """两模型横截面 rank 等权。"""
        return {k: (rank01(a[k]) + rank01(b[k])) / 2 for k in a if k in b}

    variants = [
        ("Ridge（现状）", scores["ridge"], keys),
        ("Ridge + 时间衰减", scores_d["ridge"], keys_d),
        ("LightGBM", scores["lgbm"], keys),
        ("HistGradientBoosting", scores["hgb"], keys),
        ("ExtraTrees", scores["et"], keys),
        ("四模型 rank 等权", scores["rank_ens"], keys),
        ("四模型 rank + 时间衰减", scores_d["rank_ens"], keys_d),
        ("Ridge+HGB 两模型等权", ens(scores["ridge"], scores["hgb"]), keys),
        ("Ridge+HGB 两模型 + 衰减", ens(scores_d["ridge"], scores_d["hgb"]), keys_d),
    ]
    results = []
    for label, sc, use in variants:
        sig = topn_signals(rows, use, sc, 1)
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                   max_positions=3, per_theme=1))
        r = {"model": label, **summarize(out, use)}
        results.append(r)
        print(f"      {label:28s} {r['total']:>+8.2f}% / MDD {r['mdd']:5.2f}% "
              f"/ Sharpe {r['sharpe']} / {r['n']} 笔", flush=True)
    out = ROOT / "artifacts" / "model_zoo.json"
    out.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                               "features": features, "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
