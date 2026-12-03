#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""5-seed LGBM 公平对照：与深度集成完全同候选帧(7443)、同闸门/过滤/持有期/阈值口径。

口径与差异说明：
- 训练严格 PIT（T+1+h <= 折末），不使用 llm_deep/run_deep.lgbm_scores 的宽松掩码；
- 候选帧用 regime_lib.cand_frame（7443 行，与深度模型可打分集合一致）；
  原 61.3% 基线用的是 rows_prod 全量 7494 行（多 43~51 行缺 20 日窗口的候选，LGBM 不需要窗口）。
- 报告：每 seed 单跑 + seed 均值/方差 + 5-seed 集成（分数平均）。
产物：cmp_lgbm_fair.json
"""
from __future__ import annotations

import itertools
import json
import sys
import time

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

import regime_lib as L
import regime_rules as RR

OUT = L.OUTDIR / "cmp_lgbm_fair.json"
SEEDS = (7, 8, 9, 10, 11)
P = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
         reg_lambda=10, subsample=.8, colsample_bytree=.8, n_jobs=4, verbosity=-1)


def lgbm_scores(df, panel, h, seed):
    out = np.full(len(df), np.nan)
    for name, tr_end, ts, te in L.FOLDS:
        ok = L.pit_train_ok(panel, h, tr_end) & df[f"ex{h}"].notna().values
        tem = ((df.day >= ts) & (df.day <= te)).values
        if ok.sum() < 200 or tem.sum() < 10:
            continue
        m = LGBMRegressor(random_state=seed, **P).fit(
            df.loc[ok, L.V5].astype(float).values, df.loc[ok, f"ex{h}"].astype(float).values)
        out[tem] = m.predict(df.loc[tem, L.V5].astype(float).values)
    return out


def per_fold_z(df, x):
    z = np.full(len(df), np.nan)
    for f, *_ in L.FOLDS:
        m = (df.fold == f).values & np.isfinite(x)
        if m.sum() > 5:
            z[m] = L.robust_z(x[m])
    return z


def boot(rec, seed=0, n_boot=4000):
    from scipy.stats import binomtest
    wins = sum(int(round(f["ex_win"] / 100.0 * f["n"])) for f in rec["folds"] if f["n"])
    n = sum(f["n"] for f in rec["folds"] if f["n"])
    if not n:
        return None
    p = wins / n
    rng = np.random.default_rng(seed)
    bs = rng.binomial(n, p, n_boot) / n * 100
    return {"wins": wins, "n": n, "ci95": [round(float(np.percentile(bs, 2.5)), 1),
                                          round(float(np.percentile(bs, 97.5)), 1)],
            "p_one_sided_vs_61.3": round(float(binomtest(wins, n, 0.613, alternative="greater").pvalue), 4)}


GATES = ["gate_baseline", "gate_lowvol", "gate_no_overext", "gate_loose", "gate_regime", "gate_all"]
FILTERS = ["f_no_zombie", "f_all", "f_atr_lt7", "f_vol_regime_atr"]


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    res = {"provenance": L.provenance(), "seeds": list(SEEDS),
           "note": "严格 PIT + 同候选帧(7443)；原 61.3% 基线为 7494 行宽松 PIT + 单 seed"}
    # 每个 seed 每个 h 的分数
    for h in (1, 2, 3):
        for s in SEEDS:
            df[f"l{s}_h{h}"] = lgbm_scores(df, panel, h, s)
        df[f"lens_h{h}"] = np.nanmean(np.vstack([df[f"l{s}_h{h}"].values for s in SEEDS]), axis=0)
        df[f"lens_zb{h}"] = per_fold_z(df, df[f"lens_h{h}"].values)
        for s in SEEDS:
            df[f"l{s}_zb{h}"] = per_fold_z(df, df[f"l{s}_h{h}"].values)
        print(f"[cmp] h{h} scores done {time.time()-t0:.0f}s", flush=True)

    # ---------- 单 seed 方差（参考配置） + 集成 ----------
    ref = [("gate_baseline", "f_no_zombie", 1, "raw", 0.0),
           ("gate_baseline", "f_all", 1, "raw", 0.0),
           ("gate_baseline", "f_no_zombie", 1, "zb", 0.0),
           ("gate_lowvol", "f_no_zombie", 1, "zb", 0.0),
           ("gate_loose", "f_no_zombie", 3, "zb", 0.0),
           ("gate_all", "f_no_zombie", 3, "zb", 0.0)]
    rows = {}
    for (g, f, hold, kind, thr) in ref:
        key = f"{g}|{f}|hold{hold}|{kind}{thr}"
        col_s = f"l{{s}}_{'zb' if kind=='zb' else 'h'}{hold}"
        per = {}
        for s in SEEDS:
            col = col_s.format(s=s)
            m = np.isfinite(df[col].values) & RR.gate_mask_any(df, g) & RR.filter_mask_any(df, f) \
                & (df[col].values > thr)
            r = L.evaluate(df, ctx, col, m, hold, f"lgbm_s{s}|{key}")
            per[s] = {"n": r["n"], "ex_win": r["ex_win"],
                      "folds": [(x["name"], x["n"], x["ex_win"]) for x in r["folds"]]}
        col = f"lens_{'zb' if kind=='zb' else 'h'}{hold}"
        m = np.isfinite(df[col].values) & RR.gate_mask_any(df, g) & RR.filter_mask_any(df, f) \
            & (df[col].values > thr)
        re_ = L.evaluate(df, ctx, col, m, hold, f"lgbm_ens5|{key}")
        ws = [v["ex_win"] for v in per.values()]
        rows[key] = {"per_seed": {str(k): v for k, v in per.items()},
                     "seed_mean": round(float(np.mean(ws)), 2),
                     "seed_std": round(float(np.std(ws)), 2),
                     "seed_min": min(ws), "seed_max": max(ws),
                     "ens5": {"n": re_["n"], "ex_win": re_["ex_win"], "cum": re_["cum"],
                              "mdd": re_["mdd"],
                              "folds": [(x["name"], x["n"], x["ex_win"]) for x in re_["folds"]],
                              "ci": boot(re_)}}
        print(f"[cmp] {key:48s} seeds=" + " ".join(f"{k}:{v['ex_win']}({v['n']})" for k, v in per.items())
              + f" | mean={rows[key]['seed_mean']:.1f}±{rows[key]['seed_std']:.1f}"
              + f" ens5={re_['ex_win']}({re_['n']})", flush=True)
    res["ref_configs"] = rows

    # ---------- 全网格（5-seed 集成） ----------
    recs = []
    gm = {g: RR.gate_mask_any(df, g) for g in GATES}
    fm = {f: RR.filter_mask_any(df, f) for f in FILTERS}
    for hold in (1, 2, 3):
        for kind, thr_list in (("h", (0.0, 0.2)), ("zb", (0.0,))):
            col = f"lens_{kind}{hold}"
            base = np.isfinite(df[col].values)
            for g, f in itertools.product(GATES, FILTERS):
                m0 = base & gm[g] & fm[f]
                for thr in thr_list:
                    m = m0 & (df[col].values > thr)
                    if m.sum() < 20:
                        continue
                    r = L.evaluate(df, ctx, col, m, hold,
                                   f"lgbm_ens5|hold{hold}|{g}|{f}|{kind}{thr}",
                                   {"hold": hold, "gate": g, "filter": f, "score": kind, "thr": thr})
                    if r:
                        recs.append(r)
    el = [r for r in recs if r["n"] >= 80]
    el.sort(key=lambda r: (-r["ex_win"], -r["n"]))
    res["grid_n"] = len(recs)
    res["eligible_n80"] = el[:30]
    res["best_n80"] = el[0] if el else None
    res["best_n80_ci"] = boot(el[0]) if el else None
    print(f"[cmp] grid {len(recs)} cfg, n>=80 = {len(el)}", flush=True)
    for r in el[:8]:
        print(f"  {r['name']:56s} n={r['n']:3d} w={r['ex_win']:5.1f} "
              f"{[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[cmp] done {time.time()-t0:.0f}s -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
