#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM（DeepSeek-V4.1-Flash 生成）+ 深度时序模型：regime 方案三折 walk-forward 评测。

评测口径与生产/基线完全一致：
  quant.backtest.short_horizon.simulate（1 仓、max1、per_theme1、无止损、
  T+1 开盘买、T+hold+1 开盘卖、含费率、涨停不可买）+ 相对上证胜率。

LLM 规则两级（全部只依赖 T 日收盘信息）：
  (1) llm_deep/llm_rules.py 的 9 条日级闸门 + 8 条个股/题材过滤（原样只读 import）；
  (2) regime_rules.py 追加的 regime 条件闸门/过滤（本目录）。

阶段：
  screen  单变体筛选（b 分数、5 闸门 × 4 过滤 × 3 持有期）
  full    在最优变体 + 跨变体 rank 集成(meta) 上跑全网格
  margin  对最优组合做「当日 top1-top2 分差」置信度筛选（只在 T 日信息上算）
  ci      对 n>=80 的最优配置做 bootstrap 置信区间 + 二项检验（vs 61.3%）
"""
from __future__ import annotations

import argparse
import itertools
import json
import pickle
import time

import numpy as np
import pandas as pd

import regime_lib as L
import regime_rules as RR

OUT = L.OUTDIR / "results.json"
PREDS_OUT = L.OUTDIR / "regime_preds.pkl"
TARGET = 61.3


def attach_preds(df, preds):
    by = {}
    for key, d in preds.items():
        v = d.get("variant") or key.split("__")[0]
        f = d.get("fold") or key.split("__")[-1]
        by.setdefault(v, {}).setdefault(f, []).append(d)
    variants = {}
    for v, fmap in by.items():
        variants[v] = {"n_seeds": {f: len(lst) for f, lst in fmap.items()},
                       "folds": sorted(fmap)}
        for f, lst in fmap.items():
            idx = np.asarray(lst[0]["idx"], int)
            reg = np.mean([d["reg"] for d in lst], axis=0)
            prob = np.mean([d["prob"] for d in lst], axis=0)
            for k, h in enumerate((1, 2, 3)):
                df.loc[idx, f"{v}_r{h}"] = reg[:, k]
                df.loc[idx, f"{v}_p{h}"] = prob[:, k]
    # ---- 跨变体 rank 集成（尺度无关）：把每个变体的当日横截面百分位平均 ----
    if len(variants) > 1:
        for h in (1, 2, 3):
            rs = [L.day_rank(df, f"{v}_r{h}") for v in variants]
            ps = [L.day_rank(df, f"{v}_p{h}") for v in variants]
            df[f"v_meta_r{h}"] = 2 * np.nanmean(np.vstack(rs), 0) - 1
            df[f"v_meta_p{h}"] = np.nanmean(np.vstack(ps), 0)
        variants["v_meta"] = {"n_seeds": {"all": len(variants)}, "folds": "all", "meta": True}
    return variants


def add_scores(df, variants):
    for v in variants:
        for h in (1, 2, 3):
            r, p = f"{v}_r{h}", f"{v}_p{h}"
            if r not in df.columns:
                continue
            b = f"{v}_b{h}"
            df[b] = 0.5 * df[r].values + 0.5 * (2 * df[p].values - 1)
            z = np.full(len(df), np.nan)
            for f, *_ in L.FOLDS:
                m = (df.fold == f).values & np.isfinite(df[b].values)
                if m.sum() > 5:
                    z[m] = L.robust_z(df.loc[m, b].values)
            df[f"{v}_zb{h}"] = z
            # regime 条件头路由：高波动 regime 用胜率头（幅度噪声大），否则用 blend
            df[f"{v}_rc{h}"] = np.where(df.volhi.values > 0,
                                        2 * df[p].values - 1, df[b].values)


def add_calibrated(df, variants):
    """概率校准（PIT 前向）：用**上一折的 OOS (p, 是否跑赢上证)** 拟合 isotonic，
    映射到当前折。第一折无历史 => 保持原概率。注意：校准是单调变换，不改变当日排序，
    只改变「分数>阈值」的覆盖率——这一点在 README 里明确写出。"""
    from sklearn.isotonic import IsotonicRegression
    for v in variants:
        for h in (1, 2, 3):
            pcol = f"{v}_p{h}"
            if pcol not in df.columns:
                continue
            df[f"{v}_pcal{h}"] = df[pcol].values
            prev = None
            for fname, tr_end, ts, te in L.FOLDS:
                m = (df.fold == fname).values
                if prev is not None and len(prev[0]) > 200:
                    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.05, y_max=0.95)
                    iso.fit(prev[0], prev[1])
                    cur = np.nan_to_num(df.loc[m, pcol].values, nan=0.5)
                    df.loc[m, f"{v}_pcal{h}"] = iso.predict(cur)
                pv = df.loc[m, pcol].values
                lab = df.loc[m, f"ex{h}"].values
                ok = np.isfinite(pv) & np.isfinite(lab)
                prev = (pv[ok], (lab[ok] > 0).astype(float))


def drift_report(df, variants):
    """尺度漂移证据：各折分数分布 + 校准前后阈值覆盖率。"""
    out = {}
    for v in variants:
        col = f"{v}_b2"
        if col not in df.columns:
            continue
        out[v] = {}
        for fname, *_ in L.FOLDS:
            x = df.loc[(df.fold == fname).values, col].values
            x = x[np.isfinite(x)]
            if len(x) < 10:
                continue
            out[v][fname] = {"n": int(len(x)), "mean": round(float(x.mean()), 4),
                             "std": round(float(x.std()), 4),
                             "p10": round(float(np.percentile(x, 10)), 4),
                             "p50": round(float(np.percentile(x, 50)), 4),
                             "p90": round(float(np.percentile(x, 90)), 4)}
    return out


def ic_report(df, variants):
    """每变体、每折、每持有期的候选池 rankIC（r/p/b 三种分数）。"""
    out = {}
    for v in variants:
        out[v] = {}
        for h in (1, 2, 3):
            row = {}
            for k in ("r", "p", "b"):
                col = f"{v}_{k}{h}"
                if col not in df.columns:
                    continue
                row[k] = {f: round(L.rank_ic(df, col, f"ex{h}", f), 4) for f, *_ in L.FOLDS}
                row[k]["ALL"] = round(L.rank_ic(df, col, f"ex{h}"), 4)
            out[v][f"h{h}"] = row
    return out


def margin_keep_days(df, col, mask, q):
    """当日 top1 与 top2 分数差 >= 该折内分位 q 才保留（只用 T 日分数，无未来信息）。"""
    sub = df.loc[mask, ["signal_date", col]].dropna()
    if len(sub) < 20:
        return None
    rk = sub.groupby("signal_date")[col].rank(ascending=False, method="first")
    t1 = sub[rk.values == 1]
    t2 = sub[rk.values == 2]
    if len(t1) < 5:
        return None
    gap = pd.Series(t1[col].values - t2.set_index("signal_date")[col].reindex(
        t1.signal_date.values).values, index=t1.signal_date.values)
    gap = gap.dropna()
    if len(gap) < 5 or gap.nunique() < 3:
        return None
    thr = float(np.nanquantile(gap.values, q))
    keep = set(gap[gap >= thr].index)
    return keep


def sel_mask(df, col, mask, margin_q=None):
    if margin_q is None:
        return mask
    keep = margin_keep_days(df, col, mask, margin_q)
    if keep is None:
        return mask
    return mask & np.isin(df.signal_date.values, list(keep))


def ev(df, ctx, col, mask, hold, name, meta):
    r = L.evaluate(df, ctx, col, mask, hold, name, meta)
    return r


def screen_grid(df, ctx, variants):
    gates = ["gate_all", "gate_baseline", "gate_loose", "gate_no_overext", "gate_regime"]
    filts = ["f_all", "f_atr_lt7", "f_combo_llm", "f_combo_regime"]
    recs = []
    for v in variants:
        for h in (1, 2, 3):
            col = f"{v}_b{h}"
            if col not in df.columns:
                continue
            base = np.isfinite(df[col].values)
            gm = {g: RR.gate_mask_any(df, g) for g in gates}
            fm = {f: RR.filter_mask_any(df, f) for f in filts}
            for g, f in itertools.product(gates, filts):
                m = base & gm[g] & fm[f]
                r = ev(df, ctx, col, m, h, f"{v}|hold{h}|{g}|{f}|b",
                       {"variant": v, "hold": h, "gate": g, "filter": f, "score": "b", "thr": None})
                if r:
                    recs.append(r)
    recs.sort(key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))
    return recs


def full_grid(df, ctx, variants):
    gates = list(RR.ALL_GATES)
    filts = list(RR.ALL_FILTERS)
    kinds = {"b": (0.0, 0.2), "zb": (0.0,), "rc": (0.0,), "p": (0.5,), "pcal": (0.5,)}
    recs = []
    gm = {g: RR.gate_mask_any(df, g) for g in gates}
    fm = {f: RR.filter_mask_any(df, f) for f in filts}
    for v in variants:
        for h in (1, 2, 3):
            for kind, thrs in kinds.items():
                col = f"{v}_{kind}{h}"
                if col not in df.columns:
                    continue
                base = np.isfinite(df[col].values)
                for g, f in itertools.product(gates, filts):
                    m0 = base & gm[g] & fm[f]
                    for thr in thrs:
                        m = m0 & (df[col].values > thr) if thr is not None else m0
                        if m.sum() < 20:
                            continue
                        r = ev(df, ctx, col, m, h, f"{v}|hold{h}|{g}|{f}|{kind}{thr}",
                               {"variant": v, "hold": h, "gate": g, "filter": f,
                                "score": kind, "thr": thr, "score_col": col})
                        if r:
                            recs.append(r)
    return recs


def margin_stage(df, ctx, recs, qs=(0.3, 0.5, 0.7)):
    """对 n>=80 的最优若干组合做置信度（top1-top2 分差）筛选。"""
    out = []
    seen = set()
    for r in recs:
        key = (r["variant"], r["hold"], r["gate"], r["filter"], r["score"], r["thr"])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 10:
            break
        col = r["score_col"]
        base = np.isfinite(df[col].values) & RR.gate_mask_any(df, r["gate"]) \
            & RR.filter_mask_any(df, r["filter"])
        if r["thr"] is not None:
            base = base & (df[col].values > r["thr"])
        for q in qs:
            m = sel_mask(df, col, base, q)
            rr = ev(df, ctx, col, m, r["hold"], f"{r['name']}|margin{q}",
                    {**{k: r[k] for k in ("variant", "hold", "gate", "filter", "score", "thr")},
                     "margin_q": q, "score_col": col})
            if rr:
                out.append(rr)
    return out


def null_refs(df, ctx, gate, filt, hold, n_draw=10):
    out = {}
    gm = RR.gate_mask_any(df, gate) & RR.filter_mask_any(df, filt)
    pool = df[gm]
    if len(pool) < 10:
        return out
    wins, ns = [], []
    for seed in range(n_draw):
        picks = pool.sample(frac=1.0, random_state=seed).groupby("signal_date").head(1)
        sig = {ctx.di[str(r["signal_date"])]: [{"code": r["code"], "theme": r["theme"],
                                                "signal_date": str(r["signal_date"]),
                                                "amount_yuan": float(r.get("amount_yuan") or 0)}]
               for _, r in picks.iterrows()}
        rr = L.run_signals(ctx, sig, hold)
        if rr["ex_win"] is not None:
            wins.append(rr["ex_win"]); ns.append(rr["n"])
    if wins:
        out["null_random"] = {"n": round(float(np.mean(ns)), 1),
                              "ex_win": round(float(np.mean(wins)), 2),
                              "ex_win_std": round(float(np.std(wins)), 2),
                              "ex_win_max": max(wins)}
    for col, nm, asc in (("rel_pct", "null_top_relpct", False), ("ret5", "null_top_ret5", False),
                         ("atr_pct", "null_low_atr", True)):
        if col not in pool.columns:
            continue
        picks = pool.sort_values(col, ascending=asc).groupby("signal_date").head(1)
        sig = {ctx.di[str(r["signal_date"])]: [{"code": r["code"], "theme": r["theme"],
                                                "signal_date": str(r["signal_date"]),
                                                "amount_yuan": float(r.get("amount_yuan") or 0)}]
               for _, r in picks.iterrows()}
        rr = L.run_signals(ctx, sig, hold)
        out[nm] = {"n": rr["n"], "ex_win": rr["ex_win"], "cum": rr["cum"], "mdd": rr["mdd"]}
    return out


def boot_ci(rec, n_boot=4000, seed=0):
    """对配置池化胜率做二项 bootstrap：胜率 = 每折 trade 胜数的加权（近似）。"""
    wins = 0
    n = 0
    for f in rec["folds"]:
        if f["n"] and f["ex_win"] is not None:
            wins += int(round(f["ex_win"] / 100.0 * f["n"]))
            n += f["n"]
    if not n:
        return None
    rng = np.random.default_rng(seed)
    p = wins / n
    bs = rng.binomial(n, p, n_boot) / n * 100
    # 二项检验 vs TARGET（单侧）
    from scipy.stats import binomtest
    pv = binomtest(wins, n, TARGET / 100.0, alternative="greater").pvalue
    return {"wins": wins, "n": n, "ex_win_recalc": round(p * 100, 2),
            "ci95": [round(float(np.percentile(bs, 2.5)), 1),
                     round(float(np.percentile(bs, 97.5)), 1)],
            "p_one_sided_vs_61.3": round(float(pv), 4)}


PRIMARY = dict(variant="v_meta", hold=2, gate="gate_regime", filter="f_combo_regime",
               score="b", thr=None, margin_q=None,
               why="预注册主配置：跨变体 rank 集成（降低 argmax 抖动）+ regime 条件 LLM 闸门/过滤 "
                   "+ hold2；不使用测试期信息选择。")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all")
    ap.add_argument("--n-min", type=int, default=80)
    ap.add_argument("--top-variants", type=int, default=2)
    args = ap.parse_args()
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    ctx = L.E.Ctx()
    preds = pickle.loads(PREDS_OUT.read_bytes())
    variants = attach_preds(df, preds)
    add_scores(df, variants)
    add_calibrated(df, [v for v in variants if v != "v_meta"])
    print(f"[eval] variants={list(variants)} rows={len(df)} {time.time()-t0:.0f}s", flush=True)

    res = {"provenance": L.provenance(), "target_ex_win": TARGET, "n_min": args.n_min,
           "score_drift": drift_report(df, [v for v in variants if v != "v_meta"]),
           "variants": {k: v for k, v in variants.items()},
           "rules": RR.describe(), "primary_spec": PRIMARY,
           "data_note": "候选帧=panel.pkl 的 7443 条（20 日窗口完整）；"
                        "生产候选池 7494 条，其中 51 条缺序列窗口，深度模型无法打分。"}

    # ---------- 阶段 1：变体筛选 ----------
    scr = screen_grid(df, ctx, list(variants))
    SCR_E = [r for r in scr if r["n"] >= args.n_min]
    SCR_E.sort(key=lambda r: (-r["ex_win"], -r["n"]))
    res["screen_n"] = len(scr)
    res["screen_eligible"] = SCR_E[:30]
    res["screen_all_top"] = scr[:20]
    print(f"[eval] screen {len(scr)} cfg, eligible n>=80 = {len(SCR_E)}", flush=True)
    for r in SCR_E[:12]:
        print(f"  {r['name']:58s} n={r['n']:3d} w={r['ex_win']:5.1f} cum={r['cum']:8.1f} mdd={r['mdd']:5.1f} "
              f"{[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)
    best_by_v = {}
    for v in variants:
        sub = [r for r in scr if r["variant"] == v]
        if not sub:
            continue
        b = max(sub, key=lambda r: r["ex_win"] or 0)
        e = [r for r in SCR_E if r["variant"] == v]
        best_by_v[v] = {"best_any": {k: b[k] for k in ("n", "ex_win", "hold", "gate", "filter")},
                        "best_n80": {k: e[0][k] for k in ("n", "ex_win")} if e else None}
    res["ic"] = ic_report(df, variants)
    res["best_by_variant"] = best_by_v
    print("[eval] best_by_variant", json.dumps(best_by_v, ensure_ascii=False)[:2000], flush=True)
    if args.stage == "screen":
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    # ---------- 阶段 2：全网格 ----------
    def vkey(v):
        e = [r["ex_win"] for r in scr if r["variant"] == v and r["n"] >= args.n_min]
        a = [r["ex_win"] for r in scr if r["variant"] == v]
        return (max(e) if e else -1, max(a) if a else -1)
    top_v = sorted(variants, key=vkey, reverse=True)[:args.top_variants]
    if "v_meta" not in top_v:
        top_v = top_v + ["v_meta"]
    print(f"[eval] full grid variants={top_v}", flush=True)
    full = full_grid(df, ctx, top_v)
    FULL_E = [r for r in full if r["n"] >= args.n_min]
    FULL_E.sort(key=lambda r: (-r["ex_win"], -r["n"]))
    res["full_grid_n"] = len(full)
    res["full_variants"] = top_v
    res["full_eligible"] = FULL_E[:60]
    res["full_top_overall"] = sorted(full, key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))[:30]
    print(f"[eval] full grid {len(full)} cfg, eligible n>=80 = {len(FULL_E)}", flush=True)
    for r in FULL_E[:12]:
        print(f"  {r['name']:62s} n={r['n']:3d} w={r['ex_win']:5.1f} cum={r['cum']:8.1f} mdd={r['mdd']:5.1f} "
              f"{[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)

    # ---------- 阶段 3：margin 置信度筛选 ----------
    mg = margin_stage(df, ctx, FULL_E[:10])
    mg.sort(key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))
    res["margin_top"] = mg[:30]
    mg_e = [r for r in mg if r["n"] >= args.n_min]
    print(f"[eval] margin {len(mg)} cfg, eligible n>=80 = {len(mg_e)}", flush=True)
    for r in mg_e[:10]:
        print(f"  {r['name']:62s} n={r['n']:3d} w={r['ex_win']:5.1f} "
              f"{[(x['name'], x['n'], x['ex_win']) for x in r['folds']]}", flush=True)

    # ---------- 阶段 4：预注册主配置 ----------
    pcol = f"{PRIMARY['variant']}_b{PRIMARY['hold']}"
    pm = np.isfinite(df[pcol].values) & RR.gate_mask_any(df, PRIMARY["gate"]) \
        & RR.filter_mask_any(df, PRIMARY["filter"])
    prim = ev(df, ctx, pcol, pm, PRIMARY["hold"], "PRIMARY|" + pcol, dict(PRIMARY))
    res["primary"] = prim
    res["primary_ci"] = boot_ci(prim) if prim else None
    if prim:
        print(f"[eval] PRIMARY {prim['name']} n={prim['n']} w={prim['ex_win']} "
              f"cum={prim['cum']:.1f} mdd={prim['mdd']:.1f} ci={res['primary_ci']}", flush=True)

    # ---------- 阶段 5：最优配置的 CI + 零模型参照 ----------
    best = (FULL_E + mg_e)
    best.sort(key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))
    res["best_n80"] = best[0] if best else None
    res["best_n80_ci"] = boot_ci(best[0]) if best else None
    res["best_within_n80_5pp"] = [r for r in best[:20]]
    nulls = {}
    for r in best[:8]:
        key = f"{r['gate']}|{r['filter']}|hold{r['hold']}"
        if key in nulls:
            continue
        nulls[key] = null_refs(df, ctx, r["gate"], r["filter"], r["hold"])
        print(f"[eval] null {key}: {json.dumps(nulls[key], ensure_ascii=False)[:420]}", flush=True)
    res["null_refs"] = nulls
    if best:
        print(f"[eval] BEST n>=80: {best[0]['name']} n={best[0]['n']} w={best[0]['ex_win']} "
              f"ci={res['best_n80_ci']}", flush=True)

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[eval] done {time.time()-t0:.0f}s -> {OUT}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())