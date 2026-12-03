#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多种子深度集成评测（v3_regbal，seed 7/8/9/10/11）。

- 集成方式：同一折内对 reg / prob 做算术平均（seed 集成），再合成 b=0.5·reg+0.5·(2p-1)；
  同时也给出「逐日横截面百分位 rank 平均」，对分数尺度差异不敏感。
- 阈值：折内稳健 z（zb>0，≈折内中位数以上），只用该折自己的分数分布，无标签 => PIT。
- 报告：每 seed 单独结果（seed 方差）+ k=1..5 集成结果 + 每折明细。
产物：ensemble_eval.json
"""
from __future__ import annotations

import itertools
import json
import pickle
import sys
import time

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd

import regime_lib as L
import regime_rules as RR

OUT = L.OUTDIR / "ensemble_eval.json"
SEEDS = (7, 8, 9, 10, 11)


def load_seed_preds():
    """{seed: {fold: pred_dict}}"""
    out = {}
    for s in SEEDS:
        if s == 7:
            p = L.OUTDIR / "regime_preds.pkl"
            if not p.exists():
                continue
            obj = pickle.loads(p.read_bytes())
            obj = {k: v for k, v in obj.items() if k.startswith("v3_regbal__")}
        else:
            p = L.OUTDIR / f"preds_s{s}.pkl"
            if not p.exists():
                continue
            obj = pickle.loads(p.read_bytes())
        if not obj:
            continue
        d = {}
        for key, v in obj.items():
            fold = v.get("fold") or key.split("__")[-1]
            d[fold] = v
        out[s] = d
    return out


def score_cols(df, seeds, tag, seed_list, h):
    """把若干 seed 的 reg/prob 平均写入 df，返回 (r 列名, p 列名, b 列名, rank 列名)。"""
    per_fold = {}
    for s in seed_list:
        for fold, d in seeds[s].items():
            per_fold.setdefault(fold, []).append((s, d))
    rcol, pcol, bcol, kcol = f"{tag}_r{h}", f"{tag}_p{h}", f"{tag}_b{h}", f"{tag}_kr{h}"
    df[rcol] = np.nan
    df[pcol] = np.nan
    for fold, lst in per_fold.items():
        idx = np.asarray(lst[0][1]["idx"], int)
        k = h - 1
        reg = np.mean([d["reg"][:, k] for _, d in lst], axis=0)
        prob = np.mean([d["prob"][:, k] for _, d in lst], axis=0)
        df.loc[idx, rcol] = reg
        df.loc[idx, pcol] = prob
    df[bcol] = 0.5 * df[rcol].values + 0.5 * (2 * df[pcol].values - 1)
    # rank 平均：每个 seed 自己的 b，再取逐日横截面百分位的均值
    parts = []
    for s in seed_list:
        col = f"{tag}_{s}_b{h}"
        v = np.full(len(df), np.nan)
        for fold, d in seeds[s].items():
            idx = np.asarray(d["idx"], int)
            k = h - 1
            v[idx] = 0.5 * d["reg"][:, k] + 0.5 * (2 * d["prob"][:, k] - 1)
        df[col] = v
        parts.append(L.day_rank(df, col))
    df[kcol] = np.nanmean(np.vstack(parts), axis=0)
    return rcol, pcol, bcol, kcol


def per_fold_z(df, col):
    z = np.full(len(df), np.nan)
    for f, *_ in L.FOLDS:
        m = (df.fold == f).values & np.isfinite(df[col].values)
        if m.sum() > 5:
            z[m] = L.robust_z(df.loc[m, col].values)
    return z


def add_all(df, seeds):
    meta = {}
    for k in (1, 2, 3, 4, 5):
        sl = [s for s in SEEDS if s in seeds][:k]
        if not sl:
            continue
        for h in (1, 2, 3):
            tag = f"e{k}"
            r, p, b, kr = score_cols(df, seeds, tag, sl, h)
            df[f"{tag}_zb{h}"] = per_fold_z(df, b)
            df[f"{tag}_pzb{h}"] = per_fold_z(df, p)
            df[f"{tag}_kzb{h}"] = per_fold_z(df, kr)
        meta[k] = {"seeds": sl}
    # 单 seed 结果（seed 方差用）
    for s in [x for x in SEEDS if x in seeds]:
        for h in (1, 2, 3):
            tag = f"s{s}"
            r, p, b, kr = score_cols(df, seeds, tag, [s], h)
            df[f"{tag}_zb{h}"] = per_fold_z(df, b)
    return meta


GATES = ["gate_baseline", "gate_lowvol", "gate_no_overext", "gate_loose", "gate_regime",
         "gate_regime_nochase", "gate_all"]
FILTERS = ["f_no_zombie", "f_all", "f_atr_lt7", "f_vol_regime_atr", "f_combo_llm",
           "f_combo_regime", "f_no_chase5"]


def grid(df, ctx, tags, kinds):
    recs = []
    gm = {g: RR.gate_mask_any(df, g) for g in GATES}
    fm = {f: RR.filter_mask_any(df, f) for f in FILTERS}
    for tag, holds in tags:
        for h, hold in holds:
            for kind, thr_list in kinds.items():
                col = f"{tag}_{kind}{h}"
                if col not in df.columns:
                    continue
                base = np.isfinite(df[col].values)
                for g, f in itertools.product(GATES, FILTERS):
                    m0 = base & gm[g] & fm[f]
                    for thr in thr_list:
                        m = m0 & (df[col].values > thr)
                        if m.sum() < 20:
                            continue
                        r = L.evaluate(df, ctx, col, m, hold, f"{tag}|hold{hold}|{g}|{f}|{kind}{thr}",
                                       {"tag": tag, "hold": hold, "gate": g, "filter": f,
                                        "score": kind, "thr": thr, "score_col": col})
                        if r:
                            recs.append(r)
    return recs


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


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    seeds = load_seed_preds()
    folds_of = {s: sorted(v) for s, v in seeds.items()}
    meta = add_all(df, seeds)
    print(f"[ens] seeds={ {s: folds_of[s] for s in seeds} } {time.time()-t0:.0f}s", flush=True)
    res = {"provenance": L.provenance(), "fold_coverage": {str(s): folds_of[s] for s in seeds},
           "cumulative": {str(k): v for k, v in meta.items()}}

    # ---------- 1. 单 seed（seed 方差）：参考配置族 ----------
    ref_cfgs = [("gate_baseline", "f_no_zombie", 1, "zb", 0.0),
                ("gate_baseline", "f_all", 1, "zb", 0.0),
                ("gate_lowvol", "f_no_zombie", 1, "zb", 0.0),
                ("gate_loose", "f_no_zombie", 3, "zb", 0.0),
                ("gate_all", "f_no_zombie", 3, "zb", 0.0),
                ("gate_no_overext", "f_no_zombie", 1, "zb", 0.0)]
    per_seed = {}
    for (g, f, hold, kind, thr) in ref_cfgs:
        key = f"{g}|{f}|hold{hold}|{kind}{thr}"
        row = {}
        for s in [x for x in SEEDS if x in seeds]:
            col = f"s{s}_{kind}{1 if hold == 1 else (2 if hold == 2 else 3)}"
            if col not in df.columns:
                continue
            m = np.isfinite(df[col].values) & RR.gate_mask_any(df, g) & RR.filter_mask_any(df, f) \
                & (df[col].values > thr)
            r = L.evaluate(df, ctx, col, m, hold, f"seed{s}|{key}")
            if r:
                row[s] = {"n": r["n"], "ex_win": r["ex_win"],
                          "folds": [(x["name"], x["n"], x["ex_win"]) for x in r["folds"]]}
        ws = [v["ex_win"] for v in row.values() if v["ex_win"] is not None]
        per_seed[key] = {"per_seed": {str(k): v for k, v in row.items()},
                         "mean": round(float(np.mean(ws)), 2) if ws else None,
                         "std": round(float(np.std(ws)), 2) if ws else None,
                         "min": min(ws) if ws else None, "max": max(ws) if ws else None}
        print(f"[ens] {key:52s} seeds=" +
              " ".join(f"{k}:{v['ex_win']}({v['n']})" for k, v in row.items()) +
              f" | mean={per_seed[key]['mean']} std={per_seed[key]['std']}", flush=True)
    res["per_seed_variance"] = per_seed

    # ---------- 2. k=1..5 集成的全网格（n>=80） ----------
    tags = [(f"e{k}", [(1, 1), (3, 3)]) for k in (1, 2, 3, 4, 5)]
    kinds = {"b": (0.0, 0.2), "zb": (0.0,), "p": (0.5,), "kzb": (0.0,)}
    recs = grid(df, ctx, tags, kinds)
    el = [r for r in recs if r["n"] >= 80 and r["ex_win"] is not None]
    el.sort(key=lambda r: (-r["ex_win"], -r["n"]))
    res["ensemble_grid_n"] = len(recs)
    res["ensemble_eligible"] = el[:60]
    print(f"[ens] ensemble grid {len(recs)} cfg, n>=80 = {len(el)}", flush=True)
    for r in el[:12]:
        print(f"  {r['name']:58s} n={r['n']:3d} w={r['ex_win']:5.1f} cum={r['cum']:8.1f} "
              f"mdd={r['mdd']:5.1f} {[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)
    res["best_n80"] = el[0] if el else None
    res["best_n80_ci"] = boot(el[0]) if el else None
    # 每个 k 的最好
    res["best_by_k"] = {}
    for k in (1, 2, 3, 4, 5):
        sub = [r for r in el if r["tag"] == f"e{k}"]
        if sub:
            res["best_by_k"][k] = {kk: sub[0][kk] for kk in ("name", "n", "ex_win", "cum", "mdd")}
            res["best_by_k"][k]["ci"] = boot(sub[0])
            print(f"[ens] k={k} best {sub[0]['name']} n={sub[0]['n']} w={sub[0]['ex_win']} "
                  f"ci={res['best_by_k'][k]['ci']}", flush=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ens] done {time.time()-t0:.0f}s -> {OUT}", flush=True)


if __name__ == "__main__":
    main()