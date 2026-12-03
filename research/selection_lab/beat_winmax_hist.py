#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 7: 训练集扩到 2022-2023（rows_hist pt1），测试仍为 2025-2026 同一候选池。

假设：当前基线只用 2024 一年训练（7494 行），样本太少、方差大；
llm_deep_v2 重建了 2022 起的候选行（1187 天）。用更长历史训练应降低 seed 方差、
提高相对胜率——这是「加数据」而不是「调阈值」。

输出：research/selection_lab/beat_winmax_hist.json
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
HIST = ROOT / "research/selection_lab/llm_deep_v2/rows_hist.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_hist.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def main() -> int:
    o = pickle.loads(HIST.read_bytes())
    days = list(o["days"])
    di = {d: i for i, d in enumerate(days)}
    rows = []
    for k, lst in o["pt1"].items():
        d = days[k]
        for r in lst:
            x = dict(r)
            x["signal_date"] = d
            rows.append(x)
    df = pd.DataFrame(rows)
    missing = [c for c in V5 if c not in df.columns]
    print(f"[data] rows={len(df)} days={df.signal_date.nunique()} missing={missing}")
    if missing:
        return 2
    mkt = pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i + 1], days[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)
    print(f"[all] rows={len(df)} labeled={df.ex1.notna().sum()} "
          f"range={df.signal_date.min()}→{df.signal_date.max()}")

    results = []
    for mode in ("2024only", "2022+", "2023+"):
        for seed in (7, 11, 23):
            sig = {}
            for fname, tr_end, ts, te in FOLDS:
                tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
                if mode == "2022+":
                    pass
                elif mode == "2023+":
                    tr = tr[tr.signal_date >= "20230101"]
                te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
                m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
                te_df["score"] = m.predict(te_df[V5].astype(float).values)
                sub = te_df[(te_df.score > 0) & (te_df.idx_pct > 0.5) & (te_df.breadth > 0.55)]
                for day, g in sub.groupby("signal_date"):
                    g = g.sort_values("score", ascending=False).head(1)
                    if g.empty:
                        continue
                    r = g.iloc[0]
                    sig[di[day]] = [{"code": r["code"], "theme": r.get("theme"),
                                     "signal_date": day, "amount_yuan": float(r.get("amount_yuan") or 0)}]
            out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                       per_theme=1, stop_pct=0.0, exit_mode="open"))
            rows2 = []
            for tr_ in out["trades"]:
                ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
                ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
                rows2.append((str(tr_.get("signal_date")), ex))
            ex = np.array([r[1] for r in rows2])
            folds = {}
            for f_, _, ts2, te2 in FOLDS:
                s2 = [e for d, e in rows2 if ts2 <= d <= te2]
                if s2:
                    folds[f_] = round(float((np.array(s2) > 0).mean() * 100), 1)
            results.append({"train": mode, "seed": seed, "n": len(ex),
                            "ex_win": round(float((ex > 0).mean() * 100), 1),
                            "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2),
                            "per_fold": folds})
            print(f"{mode:10s} s{seed:<3d} n={len(ex):3d} ex_win={results[-1]['ex_win']:5.1f}% {folds}")

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
