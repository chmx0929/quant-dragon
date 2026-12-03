#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 10: 用 2022-2024 全历史训练、在**生产候选池(rows_prod)**上测试。

与 R7 的区别：R7 训练和测试都用 rows_hist（候选池不同，不可比）；
这里训练用 rows_hist（2022 起，样本量大 3 倍），测试严格用 rows_prod 的同一批候选，
与 61.3% 基线可比。

输出：research/selection_lab/beat_winmax_hist2.json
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
PROD = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_hist2.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def main() -> int:
    h = pickle.loads(HIST.read_bytes())
    hdays = [str(x) for x in h["days"]]
    hrows = []
    for k, lst in h["pt1"].items():
        for r in lst:
            x = dict(r)
            x["signal_date"] = hdays[k]
            hrows.append(x)
    dh = pd.DataFrame(hrows)
    dh["signal_date"] = dh["signal_date"].astype(str)

    p = pickle.loads(PROD.read_bytes())
    pdays = [str(x) for x in p["days"]]
    di = {d: i for i, d in enumerate(pdays)}
    prows = []
    for k, lst in p["rows"].items():
        d = pdays[int(k)]
        for r in lst:
            x = dict(r)
            x["signal_date"] = d
            prows.append(x)
    dp = pd.DataFrame(prows)
    dp["signal_date"] = dp["signal_date"].astype(str)
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20220101", end_date="20261127").sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in pdays if d in mkt}

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(pdays):
            return np.nan
        ed, xd = pdays[i + 1], pdays[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    hdays_all = sorted(mkt)
    hdi = {d: i for i, d in enumerate(hdays_all)}

    def ex1h(sig_day, code):
        i = hdi.get(sig_day)
        if i is None or i + 2 >= len(hdays_all):
            return np.nan
        ed, xd = hdays_all[i + 1], hdays_all[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    dh["ex1"] = [ex1h(d, str(c)) for d, c in zip(dh.signal_date, dh.code)]
    dp["ex1"] = [ex1sig(d, str(c)) for d, c in zip(dp.signal_date, dp.code)]
    dp["breadth"] = dp.signal_date.map(breadth)
    print(f"[data] hist rows={len(dh)} labeled={dh.ex1.notna().sum()} "
          f"prod rows={len(dp)} labeled={dp.ex1.notna().sum()}")

    results = []
    for mode in ("prod_only", "hist+prod"):
        for seed in (7, 11, 23):
            pieces = []
            for fname, tr_end, ts, te in FOLDS:
                tr_p = dp[(dp.signal_date <= tr_end) & dp.ex1.notna()]
                tr_h = dh[(dh.signal_date <= tr_end) & dh.ex1.notna()]
                tr = tr_h if mode == "hist+prod" else tr_p
                te_df = dp[(dp.signal_date >= ts) & (dp.signal_date <= te)].copy()
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
                m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
                te_df["score"] = m.predict(te_df[V5].astype(float).values)
                pieces.append(te_df[["signal_date", "code", "theme", "score", "idx_pct",
                                     "breadth", "amount_yuan"]])
            t = pd.concat(pieces, ignore_index=True)
            sub = t[(t.score > 0) & (t.idx_pct > 0.5) & (t.breadth > 0.55)]
            sig = {}
            for day, g in sub.groupby("signal_date"):
                g = g.sort_values("score", ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
            out = simulate(pdays, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000,
                                                        max_positions=1, per_theme=1,
                                                        stop_pct=0.0, exit_mode="open"))
            rows = []
            for tr_ in out["trades"]:
                ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
                ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
                rows.append((str(tr_.get("signal_date")), ex))
            ex = np.array([r[1] for r in rows])
            folds = {}
            for f_, _, ts2, te2 in FOLDS:
                s2 = [e for d, e in rows if ts2 <= d <= te2]
                if s2:
                    folds[f_] = round(float((np.array(s2) > 0).mean() * 100), 1)
            results.append({"mode": mode, "seed": seed, "n": len(ex),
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
