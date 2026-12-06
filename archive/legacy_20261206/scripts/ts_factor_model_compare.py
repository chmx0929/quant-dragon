# -*- coding: utf-8 -*-
"""Tushare 因子库：线性 / 树模型 / 神经网络的样本外对比 + 月度组合回测。

实验设计
--------
- 样本：`factor_value` 月度截面（47 期），37 个因子，全部 A 股；
- 过滤：上市 ≥ 1 年、非 ST/退市、20 日均额 ≥ 5000 万、因子覆盖 ≥ 60%；
- 标签：下一月收益的**横截面分位 − 0.5**（秩标签，抗极值）；
- 特征：每个因子在当日横截面上转成 [0,1] 分位，缺失填 0.5；
- 验证：扩展窗口 walk-forward，最少 12 个月训练，样本外 2023-12 ~ 2026-09；
- 组合：每月末选预测前 30 只等权持有 1 个月，双边成本 0.15%/次；
- 模型：Ridge（线性基线）、LightGBM（非线性树）、MLP（两层神经网络）、
  LGBM+MLP 的 rank 等权集成；
- 自选组合：`--save-portfolios` 时把最新一期四个组合写入 Tushare `p_save`。

运行：
    python scripts/ts_factor_model_compare.py --save-portfolios
产物：
    artifacts/ts_factor_model_compare.json
    reports/ts-factor-model-compare-<date>.md（控制台同时打印）
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import statistics
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor

warnings.filterwarnings("ignore", message="X does not have valid feature names")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache"
PANEL = CACHE / "ts_factor_panel_20221201_20261031.pkl"
MARKET = CACHE / "marketx_20220104_20261111.pkl"

MIN_TRAIN_MONTHS = 12
TOP_N = 30
COST = 0.0015
MIN_AMT20 = 5_000.0          # 千元 ⇒ 5000 万元
MIN_COVER = 0.6


def rank01(x: np.ndarray) -> np.ndarray:
    """横截面分位（0~1），NaN 保持 NaN。"""
    out = np.full(len(x), np.nan)
    ok = np.isfinite(x)
    n = int(ok.sum())
    if n < 2:
        return out
    order = np.argsort(x[ok], kind="mergesort")
    vals = np.empty(n)
    vals[order] = np.arange(n) / (n - 1)
    out[ok] = vals
    return out


def load_market(days: list[str], codes: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """返回 (月末收盘价矩阵, 月度收益矩阵)，用 pct_chg 复利，规避除权跳空。"""
    mkt = pickle.loads(MARKET.read_bytes())
    all_days = sorted(mkt)
    close = np.full((len(days), len(codes)), np.nan, dtype=np.float32)
    ret = np.full((len(days) - 1, len(codes)), np.nan, dtype=np.float32)
    for di, d in enumerate(days):
        row = mkt.get(d) or {}
        for j, c in enumerate(codes):
            b = row.get(c)
            if b:
                close[di, j] = float(b.get("close") or np.nan)
    for t in range(len(days) - 1):
        d0, d1 = days[t], days[t + 1]
        span = [d for d in all_days if d0 < d <= d1]
        for j, c in enumerate(codes):
            prod, seen = 1.0, False
            for d in span:
                b = (mkt.get(d) or {}).get(c)
                if not b:
                    continue
                prod *= 1 + float(b.get("pct_chg") or 0) / 100
                seen = True
            if seen:
                ret[t, j] = prod - 1
    return close, ret


def amt20_matrix(days: list[str], codes: list[str]) -> np.ndarray:
    """每个调仓日前 20 个交易日的平均成交额（千元）。"""
    mkt = pickle.loads(MARKET.read_bytes())
    all_days = sorted(mkt)
    out = np.full((len(days), len(codes)), np.nan, dtype=np.float32)
    for di, d in enumerate(days):
        pos = all_days.index(d)
        span = all_days[max(0, pos - 19):pos + 1]
        for j, c in enumerate(codes):
            vals = [float((mkt.get(x) or {}).get(c, {}).get("amount") or 0) for x in span]
            vals = [v for v in vals if v > 0]
            if vals:
                out[di, j] = statistics.fmean(vals)
    return out


def universe_mask(panel: dict, t: int, close: np.ndarray, amt: np.ndarray) -> np.ndarray:
    day = panel["dates"][t]
    n = len(panel["codes"])
    mask = np.ones(n, dtype=bool)
    for j, c in enumerate(panel["codes"]):
        nm = panel["names"].get(c) or ""
        if "ST" in nm or "退" in nm:
            mask[j] = False
            continue
        ld = panel["list_date"].get(c) or ""
        if not ld or (pd.Timestamp(day) - pd.Timestamp(ld)).days < 365:
            mask[j] = False
            continue
        if not np.isfinite(close[t, j]) or close[t, j] < 2:
            mask[j] = False
            continue
        a = amt[t, j]
        if not np.isfinite(a) or a < MIN_AMT20:
            mask[j] = False
    cov = np.isfinite(panel["mat"][t]).mean(axis=1)
    mask &= cov >= MIN_COVER
    return mask


def build_xy(panel: dict, t: int, mask: np.ndarray, ret: np.ndarray | None,
             feat_idx: list[int] | None = None):
    idx = np.where(mask)[0]
    raw = panel["mat"][t, idx]
    if feat_idx is not None:
        raw = raw[:, feat_idx]
    X = np.full((len(idx), raw.shape[1]), 0.5, dtype=np.float32)
    for k in range(raw.shape[1]):
        r = rank01(raw[:, k])
        X[:, k] = np.where(np.isfinite(r), r, 0.5)
    y = None
    if ret is not None:
        y = rank01(ret[t, idx]) - 0.5
        ok = np.isfinite(y)
        X, y = X[ok], y[ok]
        idx = idx[ok]
    return idx, X, y


def metrics(nav: list[float], bench: list[float], label: str) -> dict:
    n = len(nav)
    total = nav[-1] / nav[0] - 1 if n else 0
    ann = (1 + total) ** (12 / n) - 1 if n else 0
    rets = [nav[i] / nav[i - 1] - 1 for i in range(1, n)]
    vol = statistics.stdev(rets) * math.sqrt(12) if len(rets) > 1 else 0
    peak, mdd = -1e9, 0
    for v in nav:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    btotal = bench[-1] / bench[0] - 1 if n else 0
    return {"model": label, "months": n, "total": round(total * 100, 2),
            "ann": round(ann * 100, 2), "vol": round(vol * 100, 2),
            "sharpe": round((ann - 0.02) / vol, 2) if vol else None,
            "mdd": round(mdd * 100, 2), "bench_total": round(btotal * 100, 2),
            "excess": round((total - btotal) * 100, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--save-portfolios", action="store_true",
                    help="把最新一期四个模型的 Top30 写入 Tushare 自选组合")
    ap.add_argument("--top", type=int, default=TOP_N)
    ap.add_argument("--min-train", type=int, default=MIN_TRAIN_MONTHS)
    ap.add_argument("--panel", default=str(PANEL))
    ap.add_argument("--single-factor", default=None,
                    help="只用一个因子训练（如 yoy_net_profit），用于单因子模型对比")
    ap.add_argument("--out", default="artifacts/ts_factor_model_compare.json")
    a = ap.parse_args()

    panel_path = Path(a.panel)
    panel = pickle.loads(panel_path.read_bytes())
    dates, codes = panel["dates"], panel["codes"]
    print(f"[tsf] 面板 {len(dates)} 期 × {len(codes)} 票 × {len(panel['factors'])} 因子",
          flush=True)
    feat_idx = None
    if a.single_factor:
        feat_idx = [panel["factors"].index(a.single_factor)]
        print(f"[tsf] 单因子模式：{a.single_factor}", flush=True)
    close, ret = load_market(dates, codes)
    amt = amt20_matrix(dates, codes)
    print("[tsf] 行情/流动性矩阵完成", flush=True)

    masks = [universe_mask(panel, t, close, amt) for t in range(len(dates))]
    print("[tsf] 每期股票池：中位 %d 只" % int(np.median([m.sum() for m in masks])),
          flush=True)

    test_idx = list(range(a.min_train, len(dates) - 1))
    models = {
        "ridge": Ridge(alpha=10.0),
        "lgbm": None,
        "mlp": MLPRegressor(hidden_layer_sizes=(64, 32), activation="relu",
                            alpha=1e-3, learning_rate_init=1e-3, max_iter=300,
                            early_stopping=True, validation_fraction=0.15,
                            n_iter_no_change=20, random_state=7),
    }
    try:
        from lightgbm import LGBMRegressor
        models["lgbm"] = LGBMRegressor(
            n_estimators=300, learning_rate=0.03, num_leaves=31,
            min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
            reg_lambda=1.0, random_state=7, n_jobs=4, verbosity=-1)
    except ImportError:
        print("⚠ 未安装 lightgbm，跳过该模型", flush=True)

    preds = {k: {} for k in models}
    ics = {k: [] for k in models}
    for t in test_idx:
        Xs, ys = [], []
        for u in range(t):
            idx_u, X_u, y_u = build_xy(panel, u, masks[u], ret, feat_idx)
            if len(idx_u) >= 200:
                Xs.append(X_u)
                ys.append(y_u)
        Xtr, ytr = np.vstack(Xs), np.concatenate(ys)
        idx_t, Xt, _ = build_xy(panel, t, masks[t], None, feat_idx)
        for name, model in models.items():
            if model is None:
                continue
            if name == "mlp":
                model.fit(Xtr, ytr)
            else:
                model.fit(Xtr, ytr)
            p = model.predict(Xt)
            preds[name][t] = (idx_t, p)
            fwd = ret[t, idx_t]
            ok = np.isfinite(fwd)
            if ok.sum() > 50:
                ics[name].append(float(spearmanr(p[ok], fwd[ok]).correlation))
        # 集成：LGBM 与 MLP 的预测分位等权
        if "lgbm" in preds and "mlp" in preds:
            i1, p1 = preds["lgbm"][t]
            i2, p2 = preds["mlp"][t]
            s1 = pd.Series(p1, index=i1).rank(pct=True)
            s2 = pd.Series(p2, index=i2).rank(pct=True)
            comb = (s1.reindex(i1).values + s2.reindex(i1).values) / 2
            preds.setdefault("ensemble", {})[t] = (i1, comb)
            fwd = ret[t, i1]
            ok = np.isfinite(fwd)
            if ok.sum() > 50:
                ics.setdefault("ensemble", []).append(
                    float(spearmanr(comb[ok], fwd[ok]).correlation))
        if (t - a.min_train + 1) % 6 == 0:
            print(f"[tsf] 已预测 {t - a.min_train + 1}/{len(test_idx)} 期", flush=True)

    results, curves = [], {}
    for name in preds:
        nav, bench = [1.0], [1.0]
        for t in test_idx:
            if t not in preds[name]:
                continue
            idx, p = preds[name][t]
            order = np.argsort(-p)[:a.top]
            sel = idx[order]
            fwd = ret[t, sel]
            fwd = fwd[np.isfinite(fwd)]
            uni = ret[t, masks[t]]
            uni = uni[np.isfinite(uni)]
            if not len(fwd) or not len(uni):
                continue
            nav.append(nav[-1] * (1 + float(np.mean(fwd)) - COST))
            bench.append(bench[-1] * (1 + float(np.mean(uni))))
        curves[name] = {"nav": [round(x, 4) for x in nav],
                        "bench": [round(x, 4) for x in bench]}
        rec = metrics(nav, bench, name)
        rec["ic_mean"] = round(statistics.fmean(ics[name]), 4) if ics[name] else None
        rec["ic_ir"] = (round(statistics.fmean(ics[name]) /
                              statistics.stdev(ics[name]), 2)
                        if len(ics[name]) > 1 and statistics.stdev(ics[name]) else None)
        results.append(rec)

    print(f"\n{'模型':10s}{'月数':>4s}{'累计':>9s}{'年化':>9s}{'波动':>8s}"
          f"{'Sharpe':>8s}{'回撤':>8s}{'超额':>9s}{'IC':>8s}{'ICIR':>7s}")
    for r in results:
        print(f"{r['model']:10s}{r['months']:>4d}{r['total']:>+8.2f}%{r['ann']:>+8.2f}%"
              f"{r['vol']:>7.2f}%{r['sharpe'] if r['sharpe'] is not None else 0:>8.2f}"
              f"{r['mdd']:>+7.2f}%{r['excess']:>+8.2f}%"
              f"{(r['ic_mean'] or 0):>+8.4f}{(r['ic_ir'] or 0):>7.2f}")

    payload = {"panel": panel_path.name, "single_factor": a.single_factor, "dates": [dates[test_idx[0]], dates[test_idx[-1]]],
               "n_months": len(test_idx), "top_n": a.top, "cost": COST,
               "results": results, "curves": curves}
    out = ROOT / a.out
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")

    if a.save_portfolios:
        import scripts.backtest_plan_portfolio as B
        pro = B.TX._pro()
        t = len(dates) - 1
        Xs, ys = [], []
        for u in range(t):
            idx_u, X_u, y_u = build_xy(panel, u, masks[u], ret, feat_idx)
            if len(idx_u) >= 200:
                Xs.append(X_u)
                ys.append(y_u)
        Xtr, ytr = np.vstack(Xs), np.concatenate(ys)
        idx_t, Xt, _ = build_xy(panel, t, masks[t], None, feat_idx)
        scored = {}
        for name, model in models.items():
            if model is None:
                continue
            model.fit(Xtr, ytr)
            scored[name] = model.predict(Xt)
        if "lgbm" in scored and "mlp" in scored:
            s1 = pd.Series(scored["lgbm"]).rank(pct=True).values
            s2 = pd.Series(scored["mlp"]).rank(pct=True).values
            scored["ensemble"] = (s1 + s2) / 2
        for name, p in scored.items():
            order = np.argsort(-p)[:a.top]
            items = [{"ts_code": codes[idx_t[i]],
                      "name": panel["names"].get(codes[idx_t[i]], ""),
                      "weight": round(1 / a.top, 4),
                      "desc": f"{name} score={p[i]:.4f}"} for i in order]
            pname = f"tsf_{name}_top{a.top}"
            pro.p_save(name=pname,
                       desc=f"Tushare因子库 {dates[t]} {name} Top{a.top}（研究用途）",
                       items=items)
            print(f"[portfolio] 已保存 {pname}：{len(items)} 只", flush=True)
        print(pro.p_list().to_string(index=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
