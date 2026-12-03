#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深度+LLM 方案回测：深度模型排序分 + LLM 事件/题材规则 → 每日 Top1，hold<=3，无止损。

评测口径与基线完全一致：short_horizon.simulate（含真实费率/涨停不可买）+
相对上证胜率（trade 收益 > 同一持有期上证开盘收益）。
walk-forward 三折：2024→2025H1、2024-2025H1→2025H2、2024-2025→2026。
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research/selection_lab/llm_deep"))
import eval_lib as E  # noqa: E402
import llm_rules as LR  # noqa: E402

OUT = ROOT / "research/selection_lab/llm_deep/deep_results.json"
PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
PREDS = ROOT / "research/selection_lab/llm_deep/deep_preds.pkl"


def build_cand(panel):
    days = panel["days"]; cd = panel["cand_day"]; cc = panel["cand_code"]
    df = pd.DataFrame(panel["cand"])
    df["day_idx"] = cd; df["code_idx"] = cc
    df["day"] = [days[i] for i in cd]
    ctn = panel["CTX_names"]; C = panel["CTX"]
    for j, nm in enumerate(ctn):
        df["d_" + nm] = C[cd, j]
    df["idx_pct"] = df["d_idx_pct"]; df["breadth"] = df["d_breadth"]
    df["idx_ret5"] = df["d_idx_ret5"]; df["amt_ratio"] = df["d_amt_ratio"]
    df["day_idx_pct"] = df["d_idx_pct"]
    df["bucket"] = df["theme"].map(LR.theme_bucket)
    df["fold"] = None
    for name, tr_end, ts, te in E.FOLDS:
        df.loc[(df.day >= ts) & (df.day <= te), "fold"] = name
    for c in ["r1", "r2", "r3", "p1", "p2", "p3"]:
        df[c] = np.nan
    return df


def attach_deep(df, preds):
    for name, d in preds.items():
        idx = np.asarray(d["idx"], dtype=int)
        reg = d["reg"]; prob = d["prob"]
        df.loc[idx, "r1"] = reg[:, 0]; df.loc[idx, "r2"] = reg[:, 1]; df.loc[idx, "r3"] = reg[:, 2]
        df.loc[idx, "p1"] = prob[:, 0]; df.loc[idx, "p2"] = prob[:, 1]; df.loc[idx, "p3"] = prob[:, 2]
    return df


def lgbm_scores(df, h):
    """同折同标签口径的 LGBM 对照（不是我们方案的一部分）。"""
    p = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
             reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7, n_jobs=4, verbosity=-1)
    out = np.full(len(df), np.nan)
    for name, tr_end, ts, te in E.FOLDS:
        trm = (df.signal_date <= tr_end) & df[f"ex{h}"].notna()
        tem = (df.signal_date >= ts) & (df.signal_date <= te)
        m = LGBMRegressor(**p).fit(df.loc[trm, E.V5].astype(float).values,
                                   df.loc[trm, f"ex{h}"].astype(float).values)
        out[tem.values] = m.predict(df.loc[tem, E.V5].astype(float).values)
    return out


def gate_mask(df, gate):
    m = LR.GATES[gate]["fn"](df)
    return np.asarray(m, bool)


def evaluate(df, ctx, score_col, mask, hold, name, extra):
    sig = E.top1_signals(df, ctx, score_col, mask)
    if not sig:
        return None
    folds = []
    for fname, tr_end, ts, te in E.FOLDS:
        sm = {k: v for k, v in sig.items() if ts <= ctx.rows_days[k] <= te}
        r = E.run_signals(ctx, sm, hold)
        folds.append({"name": fname, **{k: v for k, v in r.items() if k != "trades"}})
    tot = E.run_signals(ctx, sig, hold)
    return {"name": name, "score": score_col, "hold": hold, "gate": extra["gate"],
            "filter": extra["filter"], "thr": extra["thr"],
            "n": tot["n"], "ex_win": tot["ex_win"], "ex_mean": tot["ex_mean"],
            "cum": tot["cum"], "mdd": tot["mdd"], "raw_win": tot["raw_win"],
            "signals": tot["signals"], "folds": folds}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", default="full")
    args = ap.parse_args()
    t0 = time.time()
    panel = pickle.loads(PANEL.read_bytes())
    preds = pickle.loads(PREDS.read_bytes())
    df = attach_deep(build_cand(panel), preds)
    ctx = E.Ctx()
    # 标签直接从面板取（与 eval_lib.label 同口径：T+1 开盘 → T+1+h 开盘，减上证）
    for h in (1, 2, 3):
        df[f"ex{h}"] = panel["EX"][h][df.day_idx.values, df.code_idx.values]
    print(f"[eval] cand={len(df)} preds={list(preds)} load={time.time()-t0:.0f}s", flush=True)

    records = []
    # ---------- 深度 + LLM 规则网格 ----------
    scores = {
        "reg": {1: "r1", 2: "r2", 3: "r3"},
        "prob": {1: "p1", 2: "p2", 3: "p3"},
        "blend": {1: "_b1", 2: "_b2", 3: "_b3"},
    }
    for h in (1, 2, 3):
        df[f"_b{h}"] = 0.5 * df[f"r{h}"] + 0.5 * (2 * df[f"p{h}"] - 1)
    thr_map = {"reg": [-0.2, 0.0, 0.2], "prob": [0.0, 0.55, 0.6], "blend": [-0.2, 0.0, 0.2]}
    gates = list(LR.GATES) if args.grid == "full" else ["gate_baseline", "gate_loose", "gate_looser", "gate_no_overext", "gate_all"]
    filters = list(LR.FILTERS) if args.grid == "full" else ["f_all", "f_combo_llm", "f_no_zombie", "f_heat_le4"]
    for h in (1, 2, 3):
        for stype, smap in scores.items():
            col = smap[h]
            base_ok = df[col].notna().values
            for gate in gates:
                gm = gate_mask(df, gate)
                for filt in filters:
                    fm = np.asarray(LR.FILTERS[filt]["fn"](df), bool)
                    for thr in thr_map[stype]:
                        m = base_ok & gm & fm & (df[col].values > thr)
                        r = evaluate(df, ctx, col, m, h, f"deep_{stype}_h{h}_{gate}_{filt}_thr{thr}",
                                     {"gate": gate, "filter": filt, "thr": thr})
                        if r:
                            records.append(r)
        print(f"[eval] deep h{h} done n_rec={len(records)} {time.time()-t0:.0f}s", flush=True)

    # ---------- LGBM 同折同持有期对照 ----------
    for h in (1, 2, 3):
        df[f"lgbm{h}"] = lgbm_scores(df, h)
        col = f"lgbm{h}"
        base_ok = np.isfinite(df[col].values)
        for gate in ["gate_baseline", "gate_loose", "gate_all"]:
            gm = gate_mask(df, gate)
            for filt in ["f_all", "f_combo_llm"]:
                fm = np.asarray(LR.FILTERS[filt]["fn"](df), bool)
                for thr in (0.0, 0.2):
                    m = base_ok & gm & fm & (df[col].values > thr)
                    r = evaluate(df, ctx, col, m, h, f"lgbm_h{h}_{gate}_{filt}_thr{thr}",
                                 {"gate": gate, "filter": filt, "thr": thr})
                    if r:
                        records.append(r)
        print(f"[eval] lgbm h{h} done {time.time()-t0:.0f}s", flush=True)

    records.sort(key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))
    eligible = [r for r in records if r["n"] >= 80 and r["ex_win"] is not None]
    eligible.sort(key=lambda r: (-r["ex_win"], -r["n"]))
    out = {"baseline": {"ex_win": 61.3, "n": 80, "cum": 68.33, "mdd": 21.02,
                        "note": "LGBM h1 + score>0 + idx>0.5 + breadth>0.55, hold1（已复现）"},
           "n_records": len(records), "eligible_n_ge_80": eligible[:40],
           "top_overall": records[:40], "all": records}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"eligible_top": eligible[:12]}, ensure_ascii=False, indent=2)[:6000], flush=True)
    print(f"[eval] done {time.time()-t0:.0f}s records={len(records)}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())