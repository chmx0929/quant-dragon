#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断 3：指标本身的统计噪声 / 选择抖动 —— 为什么「61.3%」不是可复现的门槛。

三件事：
1. Top1 选择的**抖动**：候选日只有 ~11 只候选，两模型分数接近时 argmax 频繁翻转；
   用 LGBM 相邻种子的 picks 重合率、以及深度变体之间的 picks 重合率量化。
2. **多种子分布**：同一口径换 random_state 的胜率极差（基线 5 种子）。
3. **功效**：真胜率 p 时，n 笔交易达到 >=61.3% 的概率（二项），以及 95% CI 宽度。
产物：diag_stability.json
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from scipy.stats import binom

sys.dont_write_bytecode = True
import regime_lib as L

OUT = L.OUTDIR / "diag_stability.json"
P = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
         reg_lambda=10, subsample=.8, colsample_bytree=.8, n_jobs=4, verbosity=-1)


def lgbm_picks(df, panel, seed, gate, h=1):
    sc = np.full(len(df), np.nan)
    for name, tr_end, ts, te in L.FOLDS:
        ok = L.pit_train_ok(panel, h, tr_end) & df[f"ex{h}"].notna().values
        tem = ((df.day >= ts) & (df.day <= te)).values
        m = LGBMRegressor(random_state=seed, **P).fit(
            df.loc[ok, L.V5].astype(float).values, df.loc[ok, f"ex{h}"].astype(float).values)
        sc[tem] = m.predict(df.loc[tem, L.V5].astype(float).values)
    df["_s"] = sc
    sub = df[(df._s > 0) & gate & np.isfinite(df._s)]
    top = sub.sort_values("_s", ascending=False).groupby("signal_date").head(1)
    return set(zip(top.signal_date, top.code))


def main():
    panel = L.load_panel()
    df = L.cand_frame(panel)
    res = {"provenance": L.provenance()}
    gate = (df.idx_pct.values > 0.5) & (df.breadth.values > 0.55)

    # ---------- 1. LGBM 种子间 picks 抖动 ----------
    picks = {s: lgbm_picks(df, panel, s, gate, 1) for s in (7, 8, 9, 10, 11)}
    jac = {}
    ss = list(picks)
    for i in range(len(ss)):
        for j in range(i + 1, len(ss)):
            a, b = picks[ss[i]], picks[ss[j]]
            jac[f"{ss[i]}-{ss[j]}"] = {"jaccard": round(len(a & b) / len(a | b), 3),
                                       "n_a": len(a), "n_b": len(b), "n_common": len(a & b)}
    res["lgbm_seed_pick_jaccard"] = jac
    print("[stab] LGBM 种子间 picks Jaccard:", json.dumps(jac, ensure_ascii=False)[:600], flush=True)

    # ---------- 1b. 深度变体之间 picks 重合 ----------
    import pickle
    pr = pickle.loads((L.OUTDIR / "regime_preds.pkl").read_bytes())
    by = {}
    for key, d in pr.items():
        by.setdefault(key, None)
    # 用 variant 的分数列（把 idx 映射回 df 行号=panel cand 行序）
    for key, d in pr.items():
        idx = np.asarray(d["idx"], int)
        v = d.get("variant"); f = d.get("fold")
        df.loc[idx, f"{v}_{f}_b2"] = 0.5 * d["reg"][:, 1] + 0.5 * (2 * d["prob"][:, 1] - 1)
    cols = [c for c in df.columns if c.endswith("_b2")]
    vp = {}
    for c in cols:
        sub = df[np.isfinite(df[c].values)]
        top = sub.sort_values(c, ascending=False).groupby("signal_date").head(1)
        vp[c.replace("_b2", "")] = set(zip(top.signal_date, top.code))
    jac2 = {}
    ks = list(vp)
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            a, b = vp[ks[i]], vp[ks[j]]
            if not a or not b:
                continue
            jac2[f"{ks[i]}|{ks[j]}"] = round(len(a & b) / len(a | b), 3)
    res["variant_pick_jaccard"] = jac2
    res["variant_pick_n"] = {k: len(v) for k, v in vp.items()}
    print("[stab] 变体间 picks Jaccard:", json.dumps(jac2, ensure_ascii=False)[:800], flush=True)

    # ---------- 2/3. 功效与噪声 ----------
    def p_reach(p_true, n, target=0.613):
        k = int(np.ceil(target * n))
        return round(float(1 - binom.cdf(k - 1, n, p_true)), 4)

    power = {}
    for n in (80, 100, 152, 216):
        power[n] = {f"{p}": p_reach(p, n) for p in (0.50, 0.53, 0.55, 0.58)}
    res["p_reach_61.3_by_n"] = power
    ci = {}
    for n in (80, 100, 152, 216):
        ci[n] = {"half_width_pp_95": round(float(1.96 * np.sqrt(0.25 / n) * 100), 1)}
    res["ci_half_width"] = ci
    # 基线 61.3% 的 bootstrap CI（n=80, 49/80）
    rng = np.random.default_rng(0)
    b = rng.binomial(80, 0.613, 4000) / 80 * 100
    res["baseline_61_3_ci95"] = [round(float(np.percentile(b, 2.5)), 1),
                                 round(float(np.percentile(b, 97.5)), 1)]
    # 现有深度最优 53.9% (n=152)
    b2 = rng.binomial(152, 0.539, 4000) / 152 * 100
    res["deep_53_9_ci95"] = [round(float(np.percentile(b2, 2.5)), 1),
                             round(float(np.percentile(b2, 97.5)), 1)]
    res["baseline_strict_seeds"] = json.loads(
        (L.OUTDIR / "baseline_strict.json").read_text(encoding="utf-8"))["baseline"]["strict"]["per_seed"]
    ws = [v["ex_win"] for v in res["baseline_strict_seeds"].values()]
    res["baseline_strict_seed_stats"] = {"mean": round(float(np.mean(ws)), 2),
                                         "std": round(float(np.std(ws)), 2),
                                         "min": min(ws), "max": max(ws),
                                         "range_pp": round(max(ws) - min(ws), 2)}
    print("[stab] 功效 (p 真值 → n 笔达到 >=61.3% 的概率):",
          json.dumps(power, ensure_ascii=False), flush=True)
    print("[stab] 95% CI 半宽:", json.dumps(ci, ensure_ascii=False), flush=True)
    print("[stab] baseline 61.3% bootstrap CI95:", res["baseline_61_3_ci95"],
          "| 53.9%/152:", res["deep_53_9_ci95"], flush=True)
    print("[stab] strict 基线种子:", res["baseline_strict_seed_stats"], flush=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[stab] done", flush=True)


if __name__ == "__main__":
    main()
