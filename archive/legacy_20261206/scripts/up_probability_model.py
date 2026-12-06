# -*- coding: utf-8 -*-
"""1–3 日上涨概率模型：从“预测收益”改成“预测会不会涨”。

目标定义（两种，分别建模）
--------------------------
- `any_up_3d`   ：T+1 开盘买入后，T+1~T+3 任一日**收盘**高于入场价（有过上涨）
- `touch_2pct_3d`：T+1~T+3 任一日**最高价** ≥ 入场价 × 1.02（有 2% 止盈机会）

为什么用分类而不是回归
----------------------
用户要的是“涨的概率大”，不是“涨多少”。收益回归的 R² 很低，排序分数也不能直接
读成概率；分类 + 样本外胜率更贴近决策。

模型
----
- LogisticRegression（线性概率基线）
- LGBMClassifier（非线性）
- 同一批 37 个 V2 因子，中位数填补 + 标准化（树模型也用同一输入，保证可比）
- 扩展窗口 walk-forward，训练截止严格早于测试首日（purge 3 日）

评估
----
- AUC / Brier / 基础上涨率
- 每日按概率取 Top1 / Top5 的**实际上涨率**与平均 T+3 收益
- 概率分箱的实际上涨率（校准检查）

产物：artifacts/up_probability_model.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.excess_model as EM
from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import FOLDS, load_panel
from scripts.factor_ablation import train_ridge
from scripts.portfolio_opt import topn_signals

try:
    from lightgbm import LGBMClassifier
except ImportError:  # pragma: no cover
    LGBMClassifier = None


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else np.nan
    except (TypeError, ValueError):
        return np.nan


def build_labels(rows, days, mkt):
    """给每条候选补两个 0/1 标签；不足 3 日的行跳过。"""
    out = {}
    for k, rr in rows.items():
        if k + 3 >= len(days):
            continue
        entry_day = days[k + 1]
        win = days[k + 1:k + 4]
        recs = []
        for r in rr:
            code = r["code"]
            b0 = (mkt.get(entry_day) or {}).get(code)
            if not b0 or not b0.get("open"):
                continue
            entry = float(b0["open"])
            closes, highs = [], []
            ok = True
            for d in win:
                b = (mkt.get(d) or {}).get(code)
                if not b or not b.get("close"):
                    ok = False
                    break
                closes.append(float(b["close"]))
                highs.append(float(b.get("high") or b["close"]))
            if not ok or not closes:
                continue
            recs.append({**r, "_entry": entry,
                         "_y_any": int(max(closes) > entry),
                         "_y_2pct": int(max(highs) >= entry * 1.02),
                         # 扣掉约 0.3% 往返成本后仍为正
                         "_y_net": int(float(r.get("stock_ret") or 0) > 0.003)})
        if recs:
            out[k] = recs
    return out


def matrix(rr, feats):
    return np.asarray([[_num(r.get(f)) for f in feats] for r in rr], dtype=float)


def daily_top(rr, prob, k):
    order = np.argsort(-prob)[:k]
    return [rr[i] for i in order]


def evaluate(rows_lab, preds, target, model_name):
    """preds: {k: np.array}；返回 AUC/Brier/Top胜率/校准分箱。"""
    ys, ps = [], []
    top1, top5 = [], []
    ret1, ret5, ret_all = [], [], []
    for k, p in preds.items():
        rr = rows_lab.get(k) or []
        if len(rr) != len(p):
            continue
        y = np.asarray([r[target] for r in rr], dtype=int)
        ys.extend(y.tolist())
        ps.extend(p.tolist())
        if len(rr):
            i1 = np.argsort(-p)[:1]
            i5 = np.argsort(-p)[:5]
            top1.extend([rr[i][target] for i in i1])
            top5.extend([rr[i][target] for i in i5])
            ret1.extend([float(rr[i].get("stock_ret") or 0) for i in i1])
            ret5.extend([float(rr[i].get("stock_ret") or 0) for i in i5])
            ret_all.extend([float(r.get("stock_ret") or 0) for r in rr])
    if not ys:
        return {}
    ys_a, ps_a = np.asarray(ys), np.asarray(ps)
    # 概率分箱（等频 10 箱）
    order = np.argsort(ps_a)
    bins = np.array_split(order, 10)
    calib = [{"p_mean": round(float(ps_a[b].mean()), 4),
              "y_rate": round(float(ys_a[b].mean()), 4), "n": int(len(b))}
             for b in bins if len(b)]
    return {"model": model_name, "target": target, "n": int(len(ys)),
            "base_rate": round(float(ys_a.mean()), 4),
            "auc": round(float(roc_auc_score(ys_a, ps_a)), 4),
            "brier": round(float(brier_score_loss(ys_a, ps_a)), 4),
            "top1_rate": round(float(np.mean(top1)), 4) if top1 else None,
            "top5_rate": round(float(np.mean(top5)), 4) if top5 else None,
            "top1_ret": round(float(np.mean(ret1)) * 100, 3) if ret1 else None,
            "top5_ret": round(float(np.mean(ret5)) * 100, 3) if ret5 else None,
            "all_ret": round(float(np.mean(ret_all)) * 100, 3) if ret_all else None,
            "calibration": calib}


def main() -> int:
    print("[1/3] 加载候选池与行情…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, _idx, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)

    print("[2/3] 构造 1–3 日标签…", flush=True)
    rows_lab = build_labels(rows, days, mkt)
    n = sum(len(v) for v in rows_lab.values())
    base = {t: statistics.fmean(r[t] for v in rows_lab.values() for r in v)
            for t in ("_y_any", "_y_2pct", "_y_net")}
    print(f"      {len(rows_lab)} 日 / {n} 行；基础上涨率 "
          f"any={base['_y_any']*100:.1f}% / 2%={base['_y_2pct']*100:.1f}% / "
          f"净正={base['_y_net']*100:.1f}%", flush=True)

    feats = EM.FEATURES_V2
    models = {
        "logit": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                              LogisticRegression(C=0.5, max_iter=1000)),
    }
    if LGBMClassifier is not None:
        models["lgbm"] = LGBMClassifier(
            n_estimators=300, learning_rate=0.03, num_leaves=15,
            min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
            reg_lambda=1.0, random_state=7, n_jobs=4, verbosity=-1)

    results = []
    all_preds = {}
    for target in ("_y_any", "_y_2pct", "_y_net"):
        for name in models:
            preds = {}
            for fname, tr_end, te_start, te_end in FOLDS:
                train = [r for k, rr in rows_lab.items()
                         if days[k] <= tr_end and days[k + 3] < te_start
                         for r in rr]
                if len(train) < 500:
                    continue
                if name == "logit":
                    clf = make_pipeline(SimpleImputer(strategy="median"),
                                        StandardScaler(),
                                        LogisticRegression(C=0.5, max_iter=1000))
                else:
                    clf = LGBMClassifier(
                        n_estimators=300, learning_rate=0.03, num_leaves=15,
                        min_child_samples=100, subsample=0.8,
                        colsample_bytree=0.8, reg_lambda=1.0,
                        random_state=7, n_jobs=4, verbosity=-1)
                Xtr = matrix(train, feats)
                ytr = np.asarray([r[target] for r in train], dtype=int)
                clf.fit(Xtr, ytr)
                for k, rr in rows_lab.items():
                    if te_start <= days[k] <= te_end:
                        preds[k] = clf.predict_proba(matrix(rr, feats))[:, 1]
                print(f"      {target} {name} {fname} 完成", flush=True)
            all_preds[(target, name)] = preds
            results.append(evaluate(rows_lab, preds, target, name))

    print(f"\n{'目标':8s}{'模型':6s}{'样本':>7s}{'基础率':>7s}{'AUC':>7s}"
          f"{'Brier':>7s}{'Top1':>7s}{'Top5':>7s}{'Top1Ret':>8s}")
    for r in results:
        print(f"{r['target']:8s}{r['model']:6s}{r['n']:>7d}{r['base_rate']*100:>6.1f}%"
              f"{r['auc']:>7.3f}{r['brier']:>7.3f}{r['top1_rate']*100:>6.1f}%"
              f"{r['top5_rate']*100:>6.1f}%{(r['top1_ret'] or 0):>+7.2f}%")

    # ---- 组合层：用概率给现行 Ridge Top1 做否决 ----
    veto = []
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)
    base_sig = topn_signals(rows, keys, scores, 1)
    pred = all_preds.get(("_y_net", "lgbm")) or all_preds.get(("_y_net", "logit"))
    if pred:
        pcode = {}
        for k, pp in pred.items():
            rr = rows_lab.get(k) or []
            if len(rr) == len(pp):
                pcode[k] = {r["code"]: float(p) for r, p in zip(rr, pp)}
        for th in (0.40, 0.45, 0.50):
            sig = {}
            for k, picks in base_sig.items():
                if not picks:
                    continue
                code = picks[0]["code"]
                pv = (pcode.get(k) or {}).get(code)
                if pv is not None and pv >= th:
                    sig[k] = picks
            res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                       max_positions=3, per_theme=1),
                           start=min(keys), end=max(keys) + 4)
            veto.append({"threshold": th, "total": res["return_pct"],
                         "mdd": res["max_drawdown_pct"], "n": res["n_trades"],
                         "win": res["win_pct"]})
            print(f"      veto p_net>={th:.2f}: {res['return_pct']:+.2f}% / "
                  f"MDD {res['max_drawdown_pct']:.2f}% / {res['n_trades']} 笔", flush=True)

    p = ROOT / "artifacts" / "up_probability_model.json"
    p.write_text(json.dumps({"base": base, "results": results, "veto": veto},
                            ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
