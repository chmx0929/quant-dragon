#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""学习型日级闸门（walk-forward）：只预测「今天这个环境里，候选池平均超额是否为正」。
输入只用 T 日收盘可知的市场上下文（CTX 11 维 + 当日候选数），
标签用训练期内候选池的平均超额（t+1+h 开盘，严格落在训练期末内）。
输出 research/selection_lab/llm_deep_v2/daygate_preds.pkl
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path
import numpy as np
from lightgbm import LGBMClassifier

ROOT = Path(r"E:/quant-dragon")
V2 = ROOT / "research/selection_lab/llm_deep_v2"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research/selection_lab/llm_deep"))
import eval_lib as E  # noqa: E402

PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
CAND = V2 / "cand_v2.pkl"
OUT = V2 / "daygate_preds.pkl"


def main():
    t0 = time.time()
    panel = pickle.loads(PANEL.read_bytes())
    cand = pickle.loads(CAND.read_bytes())
    days = panel["days"]; CTX = panel["CTX"]; EX = panel["EX"]
    tr = cand["train"]
    d, c = tr["day"], tr["code"]
    pt1 = tr["is_pt1"] > 0.5
    out = {}
    for name, tr_end, ts, te in E.FOLDS:
        e = int(np.searchsorted(days, tr_end))
        # 训练日特征 / 标签（pt1 候选池的平均超额 > 0）
        day_mean = {}
        for t in np.unique(d[(d <= e - 5) & pt1]):
            v = EX[1][t][c[(d == t) & pt1]]
            v = v[np.isfinite(v)]
            if len(v):
                day_mean[int(t)] = {1: 0, 2: 0, 3: 0}
        for t in list(day_mean):
            for h in (1, 2, 3):
                v = EX[h][t][c[(d == t) & pt1]]
                v = v[np.isfinite(v)]
                day_mean[t][h] = float(v.mean()) if len(v) else np.nan
        tr_days = sorted(day_mean)
        if len(tr_days) < 150:
            print(f"[daygate] {name}: 训练日不足 {len(tr_days)}", flush=True)
            continue
        Xtr = np.stack([np.r_[CTX[t], np.log1p(np.sum((d == t) & pt1))] for t in tr_days])
        # 测试日（该折所有交易日）
        i_ts = int(np.searchsorted(days, ts)); i_te = int(np.searchsorted(days, te, side="right")) - 1
        ts_days = list(range(i_ts, i_te + 1))
        Xte = np.stack([np.r_[CTX[t], np.log1p(np.sum((d == t) & pt1))] for t in ts_days])
        res = {"days": [days[t] for t in ts_days]}
        for h in (1, 2, 3):
            y = np.array([1.0 if day_mean[t][h] > 0 else 0.0 for t in tr_days])
            if y.mean() < 0.05 or y.mean() > 0.95:
                print(f"[daygate] {name} h{h} 标签退化 {y.mean():.2f}", flush=True)
                res[f"p{h}"] = np.full(len(ts_days), y.mean())
                continue
            m = LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=7,
                               min_child_samples=40, subsample=0.8, colsample_bytree=0.8,
                               reg_lambda=10.0, random_state=7, n_jobs=4, verbosity=-1)
            m.fit(Xtr, y)
            res[f"p{h}"] = m.predict_proba(Xte)[:, 1]
            print(f"[daygate] {name} h{h} train_pos={y.mean():.2f} "
                  f"test_mean_p={res['p'+str(h)].mean():.3f}", flush=True)
        out[name] = res
        print(f"[daygate] {name} done {time.time()-t0:.0f}s", flush=True)
    OUT.write_bytes(pickle.dumps(out, protocol=4))
    print(f"[daygate] saved {OUT}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
