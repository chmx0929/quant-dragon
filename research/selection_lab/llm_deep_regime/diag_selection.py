#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断 2：为什么 rankIC 不低却赢不了？
(1) 逐折候选池「基础胜率」：不过模型，随机/平均候选的 ex>0 比例；
(2) 各 LLM 闸门×过滤组合的池内基础胜率（0 模型的 LLM 贡献上限）；
(3) Top1 选择器对比：argmax / argmin / 顶部十分位剔除 / 概率头；
(4) 检查已有 deep_results.json 里 prob 头的表现。
产物：diag_selection.json
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

import regime_lib as L

OUT = L.OUTDIR / "diag_selection.json"
EXIST = L.LLMD / "deep_results.json"


def base_rates(df, panel):
    """各闸门×过滤下：候选池平均 ex>0 率（= 随机选股胜率），按折与池化。"""
    out = {}
    for gname in ("gate_all", "gate_loose", "gate_no_overext", "gate_baseline"):
        gm = L.gate_mask(df, gname)
        for fname in ("f_all", "f_atr_lt7", "f_combo_llm", "f_no_zombie", "f_tech",
                      "f_heat_le4", "f_streak_le3", "f_turn_lt15"):
            fm = L.filter_mask(df, fname)
            m = gm & fm
            row = {"n_cand": int(m.sum()), "n_days": int(df.loc[m, "signal_date"].nunique()),
                   "pool_win_ex1": round(float((df.loc[m, "ex1"] > 0).mean()) * 100, 1),
                   "pool_win_ex2": round(float((df.loc[m, "ex2"] > 0).mean()) * 100, 1),
                   "pool_win_ex3": round(float((df.loc[m, "ex3"] > 0).mean()) * 100, 1),
                   "pool_mean_ex2_bp": round(float(df.loc[m, "ex2"].mean()) * 1e4, 1)}
            for f, *_ in L.FOLDS:
                s = m & (df.fold == f).values
                row[f"w2_{f}"] = round(float((df.loc[s, "ex2"] > 0).mean()) * 100, 1) if s.sum() else None
            out[f"{gname}|{fname}"] = row
    return out


def top1_base_rate(df, mask_fn, col=None, hold=2):
    """给定掩码（或每折掩码），按 col 取 Top1 后，池化 & 每折 ex>0 率（不含交易成本/仓位）。"""
    m = np.asarray(mask_fn, bool)
    sub = df[m].copy()
    if col is not None:
        sub = sub[np.isfinite(sub[col])]
    if not len(sub):
        return None
    picks = sub.sort_values(col, ascending=False).groupby("signal_date").head(1) if col else \
        sub.groupby("signal_date").head(1)
    row = {"n_pick": int(len(picks)),
           "pick_win": round(float((picks[f"ex{hold}"] > 0).mean()) * 100, 1),
           "pool_win": round(float((sub[f"ex{hold}"] > 0).mean()) * 100, 1)}
    for f, *_ in L.FOLDS:
        s = picks.fold == f
        row[f] = (int(s.sum()), round(float((picks.loc[s, f"ex{hold}"] > 0).mean()) * 100, 1)) if s.sum() else (0, None)
    return row


def main():
    t0 = time.time()
    panel = L.load_panel()
    df = L.cand_frame(panel)
    res = {"provenance": L.provenance()}

    # ---------- (1)(2) 池内基础胜率 ----------
    res["pool_base_rates"] = base_rates(df, panel)
    print("[sel] pool base rates (gate_all):", flush=True)
    for k, v in res["pool_base_rates"].items():
        if k.startswith("gate_all"):
            print(f"  {k:34s} n={v['n_cand']:5d} days={v['n_days']:3d} w1={v['pool_win_ex1']:5.1f} "
                  f"w2={v['pool_win_ex2']:5.1f} w3={v['pool_win_ex3']:5.1f} "
                  f"[{v['w2_2025H1']},{v['w2_2025H2']},{v['w2_2026']}]", flush=True)
    print("[sel] best pools by w2:", flush=True)
    for k, v in sorted(res["pool_base_rates"].items(), key=lambda kv: -(kv[1]["pool_win_ex2"] or 0))[:8]:
        print(f"  {k:34s} n={v['n_cand']:5d} days={v['n_days']:3d} w2={v['pool_win_ex2']:5.1f} "
              f"[{v['w2_2025H1']},{v['w2_2025H2']},{v['w2_2026']}]", flush=True)

    # ---------- (3) 已有 deep 预测的选择器对比 ----------
    preds = json.loads(EXIST.read_text(encoding="utf-8"))
    el = preds["eligible_n_ge_80"]
    print(f"[sel] existing eligible n>=80 configs: {len(el)} best={el[0]['name']} n={el[0]['n']} w={el[0]['ex_win']}", flush=True)
    prob_cfgs = [r for r in preds["all"] if "_prob_" in r["name"] and r["n"] >= 80]
    prob_cfgs.sort(key=lambda r: -r["ex_win"])
    res["existing_prob_top"] = [{k: r[k] for k in ("name", "n", "ex_win", "cum", "mdd", "hold")}
                               for r in prob_cfgs[:10]]
    res["existing_prob_count"] = len(prob_cfgs)
    for r in prob_cfgs[:6]:
        print(f"  prob {r['name']:56s} n={r['n']:3d} w={r['ex_win']} hold={r['hold']}", flush=True)

    # 已有 deep 预测重算：argmin / 去顶部十分位 等选择器
    dp = L.pickle.loads((L.LLMD / "deep_preds.pkl").read_bytes()) if hasattr(L, "pickle") else None
    import pickle
    dp = pickle.loads((L.LLMD / "deep_preds.pkl").read_bytes())
    for c in ("r1", "r2", "r3", "p1", "p2", "p3"):
        df[c] = np.nan
    for name, d in dp.items():
        idx = np.asarray(d["idx"], int)
        df.loc[idx, ["r1", "r2", "r3"]] = d["reg"]
        df.loc[idx, ["p1", "p2", "p3"]] = d["prob"]
    for h in (1, 2, 3):
        df[f"b{h}"] = 0.5 * df[f"r{h}"] + 0.5 * (2 * df[f"p{h}"] - 1)
        df[f"b{h}_rankday"] = L.day_rank(df, f"b{h}")
        df[f"p{h}_rankday"] = L.day_rank(df, f"p{h}")
        df[f"r{h}_rankday"] = L.day_rank(df, f"r{h}")

    sel = {}
    for col in ("r2", "p2", "b2", "b2_rankday", "p2_rankday"):
        for gate in ("gate_all", "gate_loose", "gate_no_overext", "gate_baseline"):
            gm = L.gate_mask(df, gate)
            for filt in ("f_all", "f_atr_lt7", "f_combo_llm"):
                fm = L.filter_mask(df, filt)
                base = gm & fm
                # 正向 top1
                d = top1_base_rate(df, base, col)
                # 反向 top1（检验 argmax 是否被高波动端拖累）
                dd = df.copy(); dd["_neg"] = -df[col]
                dneg = top1_base_rate(dd, base, "_neg")
                key = f"{col}|{gate}|{filt}"
                sel[key] = {"top1": d, "argmin": dneg}
    res["selector_compare"] = sel
    rows = [(k, v["top1"]) for k, v in sel.items() if v["top1"]]
    rows.sort(key=lambda kv: -(kv[1]["pick_win"] or 0))
    print("[sel] top1 (argmax) best by pick_win:", flush=True)
    for k, v in rows[:12]:
        print(f"  {k:44s} n={v['n_pick']:3d} pick={v['pick_win']:5.1f} pool={v['pool_win']:5.1f} "
              f"[{v['2025H1'][1]},{v['2025H2'][1]},{v['2026'][1]}]", flush=True)
    print("[sel] argmin best:", flush=True)
    rows2 = [(k, v["argmin"]) for k, v in sel.items() if v["argmin"]]
    rows2.sort(key=lambda kv: -(kv[1]["pick_win"] or 0))
    for k, v in rows2[:8]:
        print(f"  {k:44s} n={v['n_pick']:3d} pick={v['pick_win']:5.1f} pool={v['pool_win']:5.1f} "
              f"[{v['2025H1'][1]},{v['2025H2'][1]},{v['2026'][1]}]", flush=True)

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[sel] done {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
