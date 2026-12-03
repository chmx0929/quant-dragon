#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""严格 PIT 的 LGBM 基线重估 + 多种子分布（对照门槛 61.3% 到底有多稳）。

基线口径（与生产/llm_deep 一致）：LGBM 回归 h1 超额 + score>0 + 上证涨幅>0.5% +
市场宽度>55%，hold1 / max1 / 无止损。
区别：本文件用**严格 PIT**（T+1+h <= 折末）训练，并对比旧口径（signal_date <= 折末，
会用到折末后 1~3 个交易日的标签），再给出 5 种子分布与多种子集成。
产物：baseline_strict.json
"""
from __future__ import annotations

import json
import time

import numpy as np
from lightgbm import LGBMRegressor

import regime_lib as L

OUT = L.OUTDIR / "baseline_strict.json"
P = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
         reg_lambda=10, subsample=.8, colsample_bytree=.8, n_jobs=4, verbosity=-1)


def scores(df, panel, h, seed, strict=True):
    out = np.full(len(df), np.nan)
    days = panel["days"]
    for name, tr_end, ts, te in L.FOLDS:
        if strict:
            ok = L.pit_train_ok(panel, h, tr_end) & df[f"ex{h}"].notna().values
        else:
            ok = (df.signal_date <= tr_end).values & df[f"ex{h}"].notna().values
        tem = ((df.day >= ts) & (df.day <= te)).values
        if ok.sum() < 100 or tem.sum() < 10:
            continue
        m = LGBMRegressor(random_state=seed, **P).fit(
            df.loc[ok, L.V5].astype(float).values, df.loc[ok, f"ex{h}"].astype(float).values)
        out[tem] = m.predict(df.loc[tem, L.V5].astype(float).values)
    return out


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    df["idx_pct_t"] = df.idx_pct
    res = {"provenance": L.provenance(),
           "spec": "LGBM h1 回归 + score>0 + 上证>0.5% + 宽度>55%, hold1/max1/无止损"}
    gate = ((df.idx_pct.values > 0.5) & (df.breadth.values > 0.55))

    rows = {}
    for mode in ("strict", "loose"):
        per_seed = {}
        all_sc = []
        for seed in (7, 8, 9, 10, 11):
            sc = scores(df, panel, 1, seed, strict=(mode == "strict"))
            df["_sc"] = sc
            all_sc.append(sc)
            m = np.isfinite(sc) & gate & (sc > 0)
            r = L.evaluate(df, ctx, "_sc", m, 1, f"lgbm_h1_{mode}_s{seed}")
            per_seed[seed] = {"n": r["n"], "ex_win": r["ex_win"], "cum": r["cum"], "mdd": r["mdd"],
                              "folds": [(x["name"], x["n"], x["ex_win"]) for x in r["folds"]]}
            print(f"[base] {mode} seed={seed} n={r['n']} w={r['ex_win']} cum={r['cum']:.1f} "
                  f"mdd={r['mdd']:.1f} folds={per_seed[seed]['folds']}", flush=True)
        # 多种子集成
        ens = np.nanmean(np.vstack(all_sc), axis=0)
        df["_ens"] = ens
        m = np.isfinite(ens) & gate & (ens > 0)
        re = L.evaluate(df, ctx, "_ens", m, 1, f"lgbm_h1_{mode}_ens5")
        ws = [v["ex_win"] for v in per_seed.values() if v["ex_win"] is not None]
        rows[mode] = {"per_seed": per_seed, "ens5": {"n": re["n"], "ex_win": re["ex_win"],
                                                    "cum": re["cum"], "mdd": re["mdd"],
                                                    "folds": [(x["name"], x["n"], x["ex_win"]) for x in re["folds"]]},
                      "seed_mean": round(float(np.mean(ws)), 2), "seed_std": round(float(np.std(ws)), 2),
                      "seed_min": min(ws), "seed_max": max(ws)}
        print(f"[base] {mode} ENS5 n={re['n']} w={re['ex_win']} | seed mean={np.mean(ws):.1f} "
              f"std={np.std(ws):.1f} max={max(ws)}", flush=True)
    res["baseline"] = rows

    # 深度变体（无 LLM 过滤/闸门）直接对照：加 gate_baseline 的深度 top1
    try:
        preds = L.pickle.loads((L.OUTDIR / "regime_preds.pkl").read_bytes())
        for key, d in preds.items():
            idx = np.asarray(d["idx"], int)
            for k, h in enumerate((1, 2, 3)):
                df.loc[idx, f"{key}_r{h}"] = d["reg"][:, k]
                df.loc[idx, f"{key}_p{h}"] = d["prob"][:, k]
        res["deep_with_baseline_gate"] = {}
        for key in preds:
            for h in (1, 2, 3):
                col = f"{key}_r{h}"
                if col not in df:
                    continue
                m = np.isfinite(df[col].values) & gate & (df[col].values > 0)
                r = L.evaluate(df, ctx, col, m, h, f"{key}_h{h}_gatebase_thr0")
                if r:
                    res["deep_with_baseline_gate"][f"{key}_h{h}"] = {
                        "n": r["n"], "ex_win": r["ex_win"],
                        "folds": [(x["name"], x["n"], x["ex_win"]) for x in r["folds"]]}
                    print(f"[base] deep {key} h{h} gatebase: n={r['n']} w={r['ex_win']}", flush=True)
    except FileNotFoundError:
        print("[base] no regime_preds yet", flush=True)

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[base] done {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
