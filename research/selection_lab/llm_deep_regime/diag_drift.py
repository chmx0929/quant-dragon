#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断 1：2026 分布漂移到底能不能被「近端加权 / 滚动窗口 / regime 分模型」修好？

用 LGBM 当作**快速试验台**（秒级训练）：先把训练方案的差异在 LGBM 上量化，
只有在这里证明有效的方案才值得搬到深度模型（分钟级训练）。
严格 PIT：训练标签要求 T+1+h <= tr_end。
产物：diag_drift.json
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

import regime_lib as L

OUT = L.OUTDIR / "diag_drift.json"
P = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
         reg_lambda=10, subsample=.8, colsample_bytree=.8, n_jobs=4, verbosity=-1)
H = 2  # 关注 h2（hold2 是 n>=80 的可达区）


def wscores(df, panel, h, scheme, seed=7):
    """按 fold 训练，只给测试折打分。scheme 控制训练窗口/权重/标签口径。"""
    days = panel["days"]
    out = np.full(len(df), np.nan)
    di = {d: i for i, d in enumerate(days)}
    for name, tr_end, ts, te in L.FOLDS:
        e = int(np.searchsorted(days, tr_end))
        ok = L.pit_train_ok(panel, h, tr_end) & df[f"ex{h}"].notna().values
        d = df.day_idx.values
        w = None
        if "roll" in scheme:
            m = int(scheme.split("roll")[1].split("_")[0])  # 月数
            start = e - int(m * 21)
            ok = ok & (d >= start)
        if "rec" in scheme:
            hl = float(scheme.split("rec")[1].split("_")[0])  # 半衰期（交易日）
            age = np.maximum(e - d, 0).astype(float)
            w = np.exp(-np.log(2) * age / hl)
            w = w * (len(w) / max(w.sum(), 1e-9))
        tem = (df.day >= ts) & (df.day <= te)
        if ok.sum() < 200 or tem.sum() < 10:
            continue
        y = df.loc[ok, f"ex{h}"].astype(float).values
        if "rank" in scheme:
            # 逐日横截面 rank 目标（0..1），跨期尺度稳定
            y = df.loc[ok].groupby("signal_date")[f"ex{h}"].rank(pct=True).values
        m = LGBMRegressor(random_state=seed, **P)
        m.fit(df.loc[ok, L.V5].astype(float).values, y,
              sample_weight=None if w is None else w[np.asarray(ok, bool)])
        out[tem.values] = m.predict(df.loc[tem, L.V5].astype(float).values)
    return out


def regime_split_scores(df, panel, h, seed=7):
    """按 regime 分模型：trend（指数在 MA20 上/下）× volhi 训 4 个子模型，
    测试日按其 T 日 regime 路由（路由只用 T 日信息 => PIT）。样本不足时回退全局模型。"""
    days = panel["days"]
    out = np.full(len(df), np.nan)
    for name, tr_end, ts, te in L.FOLDS:
        ok = L.pit_train_ok(panel, h, tr_end) & df[f"ex{h}"].notna().values
        tem = ((df.day >= ts) & (df.day <= te)).values
        if ok.sum() < 200 or tem.sum() < 10:
            continue
        g = LGBMRegressor(random_state=seed, **P).fit(
            df.loc[ok, L.V5].astype(float).values, df.loc[ok, f"ex{h}"].astype(float).values)
        out[tem] = g.predict(df.loc[tem, L.V5].astype(float).values)
        for r in range(4):
            trm = ok & (df.regime4.values == r)
            temm = tem & (df.regime4.values == r)
            if trm.sum() < 300 or temm.sum() < 5:
                continue
            m = LGBMRegressor(random_state=seed, **P).fit(
                df.loc[trm, L.V5].astype(float).values, df.loc[trm, f"ex{h}"].astype(float).values)
            out[temm] = m.predict(df.loc[temm, L.V5].astype(float).values)
    return out


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    res = {"provenance": L.provenance(), "h": H, "folds": [f[0] for f in L.FOLDS]}
    print("[diag] frame loaded", len(df), f"{time.time()-t0:.0f}s", flush=True)

    # ---------- 1. 候选/标签分布漂移 ----------
    drift = {}
    days = panel["days"]
    for name, tr_end, ts, te in L.FOLDS:
        sub = df[df.fold == name]
        drift[name] = {
            "n_cand": int(len(sub)), "n_days": int(sub.signal_date.nunique()),
            "cand_per_day": round(float(len(sub) / max(sub.signal_date.nunique(), 1)), 2),
            "ex1_mean_bp": round(float(sub.ex1.mean()) * 1e4, 1),
            "ex2_mean_bp": round(float(sub.ex2.mean()) * 1e4, 1),
            "ex2_std_pct": round(float(sub.ex2.std()) * 100, 2),
            "ex2_win_pct": round(float((sub.ex2 > 0).mean()) * 100, 1),
            "breadth_mean": round(float(sub.d_breadth.mean()), 3),
            "std_pct_mean": round(float(sub.d_std_pct.mean()), 3),
            "volq_mean": round(float(sub.volq.mean()), 3),
            "trend_share": round(float(sub.trend.mean()), 3),
            "risk_on_share": round(float(sub.risk_on.mean()), 3),
            "idx_ma20_mean": round(float(sub.d_idx_ma20.mean()), 4),
        }
    res["drift"] = drift
    print("[diag] drift", json.dumps(drift, ensure_ascii=False)[:900], flush=True)

    # 每折 regime 4 桶的样本量（检验分模型可行性）
    res["regime4_counts"] = {name: {int(k): int(v) for k, v in
                                    df[df.fold == name].regime4.value_counts().items()}
                             for name, *_ in L.FOLDS}

    # ---------- 2. LGBM 试验台：训练方案 → 每折 rankIC + Top1 胜率 ----------
    schemes = ["base", "rec250", "rec120", "roll12", "roll24", "roll18_rec120",
               "rec250_rank", "roll24_rec250"]
    table = {}
    scores = {}
    for s in schemes:
        scores[s] = wscores(df, panel, H, s, seed=7)
        df["sc_" + s] = scores[s]
        table[s] = {"ic": {f[0]: round(L.rank_ic(df, "sc_" + s, f"ex{H}", f[0]), 4) for f in L.FOLDS},
                    "ic_all": round(L.rank_ic(df, "sc_" + s, f"ex{H}"), 4)}
        print(f"[diag] {s:16s} {table[s]['ic']} all={table[s]['ic_all']}", flush=True)
    df["sc_regsplit"] = regime_split_scores(df, panel, H, seed=7)
    table["regsplit"] = {"ic": {f[0]: round(L.rank_ic(df, "sc_regsplit", f"ex{H}", f[0]), 4) for f in L.FOLDS},
                         "ic_all": round(L.rank_ic(df, "sc_regsplit", f"ex{H}"), 4)}
    print(f"[diag] {'regsplit':16s} {table['regsplit']['ic']}", flush=True)

    # ---------- 3. 各方案在 hold2 / 无闸门 与 gate_loose 下的 Top1 胜率 ----------
    ev = {}
    for s in list(table):
        col = "sc_" + s
        row = {}
        for gname in ("gate_all", "gate_loose", "gate_no_overext", "gate_baseline"):
            gm = L.gate_mask(df, gname)
            m = np.isfinite(df[col].values) & gm
            r = L.evaluate(df, ctx, col, m, 2, f"{s}_{gname}", {"scheme": s, "gate": gname})
            if r:
                row[gname] = {"n": r["n"], "ex_win": r["ex_win"],
                              "folds": [(x["name"], x["n"], x["ex_win"]) for x in r["folds"]]}
        ev[s] = row
        print(f"[diag] ev {s:16s} " + " | ".join(f"{g}:n={v['n']},w={v['ex_win']}" for g, v in row.items()), flush=True)
    res["scheme_table"] = table
    res["scheme_eval_hold2"] = ev
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[diag] done {time.time()-t0:.0f}s -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
