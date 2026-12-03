#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复现 LGBM 基线：LGBM h1 标签 + score>0 + idx>0.5 + breadth>0.55, hold1/max1。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "research/selection_lab/llm_deep"))
import eval_lib as E  # noqa: E402

OUT = ROOT / "research/selection_lab/llm_deep_regime/repro_prior_baseline.json"


def lgbm_fold_scores(ctx: E.Ctx, df, h: int, params=None):
    """按 fold 训练 LGBM(h 标签)，返回带 lgbm 分数的 df（仅在测试折有分数）。"""
    p = dict(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
             reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7, n_jobs=4,
             verbosity=-1)
    if params:
        p.update(params)
    out = df.copy()
    out["lgbm"] = np.nan
    for name, tr_end, ts, te in E.FOLDS:
        trm = (out.signal_date <= tr_end) & out[f"ex{h}"].notna()
        tem = (out.signal_date >= ts) & (out.signal_date <= te)
        if trm.sum() < 100 or tem.sum() < 10:
            continue
        m = LGBMRegressor(**p).fit(out.loc[trm, E.V5].astype(float).values,
                                   out.loc[trm, f"ex{h}"].astype(float).values)
        out.loc[tem, "lgbm"] = m.predict(out.loc[tem, E.V5].astype(float).values)
    return out


def main():
    ctx = E.Ctx()
    df = ctx.enrich()
    res = {"folds_hold1": [], "pooled_hold1": {}, "per_fold_hold3": None}
    # ---- 基线：h1 标签, hold1 ----
    d1 = lgbm_fold_scores(ctx, df, 1)
    mask = (d1.lgbm > 0) & (d1.idx_pct_t > 0.5) & (d1.breadth > 0.55) & d1.lgbm.notna()
    sig = E.top1_signals(d1, ctx, "lgbm", mask)
    for name, tr_end, ts, te in E.FOLDS:
        sm = {k: v for k, v in sig.items() if ts <= ctx.rows_days[k] <= te}
        res["folds_hold1"].append({"name": name, **{k: v for k, v in E.run_signals(ctx, sm, 1).items() if k != "trades"}})
    tot = E.run_signals(ctx, sig, 1)
    res["pooled_hold1"] = {k: v for k, v in tot.items() if k != "trades"}
    print(json.dumps({"folds": res["folds_hold1"], "pooled": res["pooled_hold1"]}, ensure_ascii=False, indent=2))
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())