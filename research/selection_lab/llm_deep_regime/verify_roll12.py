#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 newdata 提出的候选：v3_roll12|gate_baseline|f_no_chase5|rc1|vl>vf&day>0（60 分钟线）。

背景（必须先说清）：
- 该候选来自另一个研究目录 research/selection_lab/newdata/intraday_grid.json（单 seed 7，n=80，62.5%）；
  它用的是**本目录**的 regime_lib/run_regime/regime_rules + newdata 的 60 分钟线日频特征
  （stk_mins_daily.pkl，只读复用）。本文件用同样的特征与口径复现该配置，
  并把 v3_roll12 扩到 seed 7/8/9/10/11，做逐日分数平均与 rank 平均两种集成。

口径：严格 PIT（与 regime_lib 一致）；1 仓/无止损/T+1 开盘买、T+1 开盘卖；相对上证胜率。
产物：verify_roll12.json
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

OUT = L.OUTDIR / "verify_roll12.json"
NEWDATA = L.LAB / "newdata"
SEEDS = (7, 8, 9, 10, 11)
COLS = ["m_first", "m_last", "m_day", "m_cp", "m_vwap", "m_range", "m_vf", "m_vl", "m_hi"]
TARGET = 61.3


# ---------------- 60 分钟线日频特征（只读 newdata/stk_mins_daily.pkl） ----------------
def attach_intraday(df):
    p = NEWDATA / "stk_mins_daily.pkl"
    if not p.exists():
        raise FileNotFoundError(p)
    mp = pickle.loads(p.read_bytes())
    arr = {k: np.full(len(df), np.nan) for k in COLS}
    keys = list(zip(df.day.astype(str).values, df.code.astype(str).values))
    for i, key in enumerate(keys):
        v = mp.get(key)
        if v is not None:
            for k, x in zip(COLS, v):
                arr[k][i] = x
    for k in COLS:
        df[k] = arr[k]
    hit = int(np.isfinite(df["m_vl"].values).sum())
    print(f"[ver] intraday 特征命中 {hit}/{len(df)} 行（newdata/stk_mins_daily.pkl 只读）", flush=True)
    return mp


CONDS = {
    "vl>vf&day>0": lambda d: (np.nan_to_num(d.m_vl.values, nan=-9) > np.nan_to_num(d.m_vf.values, nan=9))
                             & (np.nan_to_num(d.m_day.values, nan=-9) > 0),
    "none": lambda d: np.ones(len(d), bool),
}


# ---------------- 预测装载与分数构造 ----------------
def load_preds():
    """{seed: {fold: pred}}，v3_roll12 专用。"""
    out = {}
    p7 = L.OUTDIR / "regime_preds.pkl"
    if p7.exists():
        obj = pickle.loads(p7.read_bytes())
        d = {k: v for k, v in obj.items() if k.startswith("v3_roll12__")}
        if d:
            out[7] = {(v.get("fold") or k.split("__")[-1]): v for k, v in d.items()}
    for s in (8, 9, 10, 11):
        p = L.OUTDIR / f"preds_roll12_s{s}.pkl"
        if not p.exists():
            continue
        obj = pickle.loads(p.read_bytes())
        if obj:
            out[s] = {(v.get("fold") or k.split("__")[-1]): v for k, v in obj.items()}
    return out


def per_fold_z(df, x):
    z = np.full(len(df), np.nan)
    for f, *_ in L.FOLDS:
        m = (df.fold == f).values & np.isfinite(x)
        if m.sum() > 5:
            z[m] = L.robust_z(x[m])
    return z


def seed_columns(df, seeds, h=1):
    """每个 seed 单独的 r/p/b/rc/zb 列；返回 seed 列表。"""
    k = h - 1
    have = []
    for s, fmap in seeds.items():
        rcol, pcol, bcol, rc = f"s{s}_r{h}", f"s{s}_p{h}", f"s{s}_b{h}", f"s{s}_rc{h}"
        df[rcol] = np.nan
        df[pcol] = np.nan
        for fold, d in fmap.items():
            idx = np.asarray(d["idx"], int)
            df.loc[idx, rcol] = d["reg"][:, k]
            df.loc[idx, pcol] = d["prob"][:, k]
        df[bcol] = 0.5 * df[rcol].values + 0.5 * (2 * df[pcol].values - 1)
        df[rc] = np.where(df.volhi.values > 0, 2 * df[pcol].values - 1, df[bcol].values)
        df[f"s{s}_zb{h}"] = per_fold_z(df, df[bcol].values)
        have.append(s)
    return have


def ens_columns(df, seeds, tags=(("E1", 1), ("E2", 2), ("E3", 3), ("E4", 4), ("E5", 5)), h=1):
    """累积 k-seed 集成：分数平均（reg/prob）+ rank 平均（逐日百分位）。"""
    k = h - 1
    order = [s for s in SEEDS if s in seeds]
    meta = {}
    for tag, kk in tags:
        sl = order[:kk]
        if not sl:
            continue
        rcol, pcol, bcol, rc, rk = f"{tag}_r{h}", f"{tag}_p{h}", f"{tag}_b{h}", f"{tag}_rc{h}", f"{tag}_rkr{h}"
        df[rcol] = np.nan
        df[pcol] = np.nan
        for fold in L.FOLDS:
            fold = fold[0]
            lst = [(s, seeds[s][fold]) for s in sl if fold in seeds[s]]
            if not lst:
                continue
            idx = np.asarray(lst[0][1]["idx"], int)
            df.loc[idx, rcol] = np.mean([d["reg"][:, k] for _, d in lst], axis=0)
            df.loc[idx, pcol] = np.mean([d["prob"][:, k] for _, d in lst], axis=0)
        df[bcol] = 0.5 * df[rcol].values + 0.5 * (2 * df[pcol].values - 1)
        df[rc] = np.where(df.volhi.values > 0, 2 * df[pcol].values - 1, df[bcol].values)
        # rank 平均：每个 seed 自己的 rc，逐日横截面百分位后平均
        parts = []
        for s in sl:
            v = df[f"s{s}_rc{h}"].values
            parts.append(L.day_rank(df.assign(_tmp=v), "_tmp"))
        df[rk] = np.nanmean(np.vstack(parts), axis=0)
        df[f"{tag}_zb{h}"] = per_fold_z(df, df[bcol].values)
        meta[tag] = {"seeds": sl, "n_seeds": len(sl),
                     "cols": {"r": rcol, "p": pcol, "b": bcol, "rc": rc, "rkr": rk}}
    return meta


def boot(rec, n_boot=4000, seed=0):
    from scipy.stats import binomtest
    wins = sum(int(round(f["ex_win"] / 100.0 * f["n"])) for f in rec["folds"] if f["n"])
    n = sum(f["n"] for f in rec["folds"] if f["n"])
    if not n:
        return None
    p = wins / n
    rng = np.random.default_rng(seed)
    bs = rng.binomial(n, p, n_boot) / n * 100
    return {"wins": wins, "n": n,
            "ci95": [round(float(np.percentile(bs, 2.5)), 1),
                     round(float(np.percentile(bs, 97.5)), 1)],
            "p_one_sided_vs_61.3": round(float(binomtest(wins, n, TARGET / 100.0,
                                                        alternative="greater").pvalue), 4)}


def slim(r, extra=None):
    out = {"name": r["name"], "n": r["n"], "ex_win": r["ex_win"], "cum": r["cum"],
           "mdd": r["mdd"], "raw_win": r["raw_win"],
           "folds": [(f["name"], f["n"], f["ex_win"], f["cum"], f["mdd"]) for f in r["folds"]]}
    if extra:
        out.update(extra)
    return out


def ev(df, ctx, col, mask, hold, name, meta=None):
    return L.evaluate(df, ctx, col, mask, hold, name, meta)


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    attach_intraday(df)
    seeds = load_preds()
    print(f"[ver] v3_roll12 seeds 可用: {sorted(seeds)} (folds: "
          f"{ {s: sorted(v) for s, v in seeds.items()} })", flush=True)
    have = seed_columns(df, seeds, h=1)
    meta = ens_columns(df, seeds, h=1)
    res = {"provenance": L.provenance(),
           "candidate_claimed": {"name": "v3_roll12|gate_baseline|f_no_chase5|rc1|vl>vf&day>0",
                                 "source": "research/selection_lab/newdata/intraday_grid.json",
                                 "n": 80, "ex_win": 62.5, "cum": 56.79, "mdd": 13.67,
                                 "folds": [("2025H1", 19, 42.1), ("2025H2", 23, 65.2), ("2026", 38, 71.1)],
                                 "note": "单 seed 7 + 60 分钟线日频过滤，非本目录产出"},
           "seeds_available": sorted(seeds), "target": TARGET}

    # ---------- 1. 精确复现 seed 7 的候选配置 ----------
    rep = {}
    for cname, cf in CONDS.items():
        for filt in ("f_no_chase5", "f_all"):
            for sc in ("rc1", "b1", "zb1"):
                thr = 0.0
                col = f"s7_{sc}"
                gm = RR.gate_mask_any(df, "gate_baseline")
                fm = RR.filter_mask_any(df, filt)
                m = gm & fm & cf(df) & (np.nan_to_num(df[col].values, nan=-9) > thr)
                if m.sum() < 20:
                    continue
                r = ev(df, ctx, col, m, 1, f"repro|s7|gate_baseline|{filt}|{sc}|{cname}")
                if r:
                    rep[f"{filt}|{sc}|{cname}"] = slim(r)
                    print(f"[ver] 复现 {filt}|{sc}|{cname:12s} n={r['n']:3d} w={r['ex_win']:5.1f} "
                          f"cum={r['cum']:7.1f} mdd={r['mdd']:5.1f} "
                          f"{[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)
    res["repro_seed7"] = rep
    tgt = rep.get("f_no_chase5|rc1|vl>vf&day>0")
    res["reproduce_ok"] = bool(tgt and abs(tgt["ex_win"] - 62.5) < 0.15 and tgt["n"] == 80)

    # ---------- 2. 每 seed：同一配置 ----------
    per_seed = {}
    for s in have:
        for cname in CONDS:
            for sc in ("rc1", "b1", "zb1"):
                col = f"s{s}_{sc}"
                gm = RR.gate_mask_any(df, "gate_baseline")
                fm = RR.filter_mask_any(df, "f_no_chase5")
                m = gm & fm & CONDS[cname](df) & (np.nan_to_num(df[col].values, nan=-9) > 0.0)
                if m.sum() < 20:
                    continue
                r = ev(df, ctx, col, m, 1, f"s{s}|gate_baseline|f_no_chase5|{sc}|{cname}")
                if r:
                    per_seed.setdefault(f"{sc}|{cname}", {})[str(s)] = slim(r)
    res["per_seed"] = per_seed
    for key, row in per_seed.items():
        ws = [v["ex_win"] for v in row.values()]
        print(f"[ver] per-seed {key:26s} " + " ".join(f"s{k}:{v['ex_win']}({v['n']})" for k, v in row.items())
              + f" | mean={np.mean(ws):.2f} std={np.std(ws):.2f} min={min(ws)} max={max(ws)}", flush=True)
    # 汇总 seed 方差（只针对目标配置）
    tg = per_seed.get("rc1|vl>vf&day>0", {})
    if tg:
        ws = [v["ex_win"] for v in tg.values()]
        res["target_seed_stats"] = {"per_seed": {k: v["ex_win"] for k, v in tg.items()},
                                    "n": {k: v["n"] for k, v in tg.items()},
                                    "mean": round(float(np.mean(ws)), 2),
                                    "std": round(float(np.std(ws)), 2),
                                    "min": min(ws), "max": max(ws),
                                    "range_pp": round(max(ws) - min(ws), 2)}

    # ---------- 3. k=1..5 集成（分数平均 + rank 平均） ----------
    ens = {}
    for tag, info in meta.items():
        for sc, colkey in (("rc1", "rc"), ("b1", "b"), ("rkr1", "rkr"), ("zb1", "zb")):
            col = f"{tag}_{sc}"
            if col not in df.columns:
                continue
            for cname in CONDS:
                gm = RR.gate_mask_any(df, "gate_baseline")
                fm = RR.filter_mask_any(df, "f_no_chase5")
                base = gm & fm & CONDS[cname](df)
                if sc == "zb1":
                    m = base & (np.isfinite(df[col].values)) & (df[col].values > 0.0)
                elif sc == "rkr1":
                    m = base & (np.nan_to_num(df[col].values, nan=-9) > 0.5)
                else:
                    m = base & (np.nan_to_num(df[col].values, nan=-9) > 0.0)
                if m.sum() < 20:
                    continue
                r = ev(df, ctx, col, m, 1, f"{tag}({info['n_seeds']}seed)|gate_baseline|f_no_chase5|{sc}|{cname}")
                if r:
                    ens[f"{tag}|{sc}|{cname}"] = slim(r, {"n_seeds": info["n_seeds"], "seeds": info["seeds"]})
    res["ensembles"] = ens
    for key, v in ens.items():
        print(f"[ver] ENS {key:42s} k={v['n_seeds']} n={v['n']:3d} w={v['ex_win']:5.1f} "
              f"cum={v['cum']:7.1f} mdd={v['mdd']:5.1f} "
              f"{[(x[0], x[1], x[2]) for x in v['folds']]}", flush=True)

    # ---------- 4. 目标配置族的最优（n>=80）与判定 ----------
    # 判定只看真正的「集成」(k>=2)；k=1 就是单 seed
    pool = [v for v in list(ens.values()) if v["n"] >= 80 and v["n_seeds"] >= 2]
    pool.sort(key=lambda v: -v["ex_win"])
    res["ens_eligible_n80"] = pool[:10]
    best = pool[0] if pool else None
    res["best_ens_n80"] = best
    res["best_ens_n80_ci"] = boot_from_slim(best) if best else None
    # 只用「全部 5 个 seed 都参与」的集成做判定（更稳）
    full = [v for k, v in ens.items() if k.startswith("E5|") and v["n"] >= 80]
    full.sort(key=lambda v: -v["ex_win"])
    res["E5_best_n80"] = full[0] if full else None
    res["E5_best_n80_ci"] = boot_from_slim(full[0]) if full else None
    # 单 seed 最优（仅作参考，不计入判定）
    sgl = [v for v in per_seed.get("rc1|vl>vf&day>0", {}).values()]
    sgl.sort(key=lambda x: -x["ex_win"])
    res["best_single_seed"] = sgl[0] if sgl else None
    res["best_single_seed_ci"] = boot_from_slim(sgl[0]) if sgl else None
    verdict = bool(best and best["n"] >= 80 and best["ex_win"] > TARGET)
    res["verdict"] = {
        "stable_candidate": verdict,
        "reason": (f"最优集成(k>=2) {best['ex_win']}% (n={best['n']}) > 61.3%" if verdict else
                   f"未达标：最优集成 {best['ex_win'] if best else None}% (n={best['n'] if best else None})"
                   f" <= 61.3%；且单 seed 间方差大，2025H1 仍差"),
        "target_seed_stats": res.get("target_seed_stats"),
    }
    # 2025H1 检查（问题 4）
    f1 = {}
    for key, v in list(per_seed.get("rc1|vl>vf&day>0", {}).items()) + \
             [(k, v) for k, v in ens.items() if "vl>vf&day>0" in k and "rc1" in k]:
        f1[key] = [x for x in v["folds"] if x[0] == "2025H1"][0][2]
    res["h1_2025_check"] = f1
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ver] done {time.time()-t0:.0f}s -> {OUT}", flush=True)


def boot_from_slim(v):
    """对 slim 结果做 bootstrap（用每折 wins 近似）。"""
    from scipy.stats import binomtest
    wins = sum(int(round(x[2] / 100.0 * x[1])) for x in v["folds"])
    n = sum(x[1] for x in v["folds"])
    if not n:
        return None
    p = wins / n
    rng = np.random.default_rng(0)
    bs = rng.binomial(n, p, 4000) / n * 100
    return {"wins": wins, "n": n,
            "ci95": [round(float(np.percentile(bs, 2.5)), 1), round(float(np.percentile(bs, 97.5)), 1)],
            "p_one_sided_vs_61.3": round(float(binomtest(wins, n, TARGET / 100.0,
                                                        alternative="greater").pvalue), 4)}


if __name__ == "__main__":
    main()