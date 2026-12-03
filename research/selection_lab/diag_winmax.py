#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断：baseline 61.3% 与自建 harness 41.3% 的差异来源。

用 top1_winmax 完全相同的代码路径重建 sig + simulate，然后把同一批交易
与「自建 ex1」逐笔对照，看差在「选了哪只」还是「收益怎么算」。
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT/"research/selection_lab/rows_prod.pkl"
CACHE = ROOT/"data/backtest/cache/marketx_20220104_20261127.pkl"
V5 = ["dist20","ma20_abs","lnamt","vr","pct","mom3","ret5","close_pos","heat","rel_pct",
      "turnover","lncirc","atr_pct","gap","idx_pct","regime_up","regime_down","c3_rank"]
FOLDS=[("2025H1","20241231","20250101","20250630"),("2025H2","20250630","20250701","20251231"),
       ("2026","20251231","20260101","20261127")]


def main():
    obj = pickle.loads(ROWS.read_bytes()); days = list(obj["days"]); di = {d:i for i,d in enumerate(days)}
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    mkt = pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0 for q in mkt[d].values()]))
               for d in days if d in mkt}

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days): return np.nan
        ed, xd = days[i+1], days[i+2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1: return np.nan
        e, x = float(q0["open"]), float(q1["open"])
        ie, ix = idxopen.get(ed), idxopen.get(xd)
        return (x/e-1) - (ix/ie-1)

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)

    preds = {}
    for fname, tr_end, ts, te in FOLDS:
        tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
        te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
        m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
                          reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7, n_jobs=2, verbosity=-1)
        m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
        te_df["lgbm"] = m.predict(te_df[V5].astype(float).values)
        preds[fname] = te_df

    sig = {}
    for fname, te_df in preds.items():
        sub = te_df[(te_df.lgbm > 0) & (te_df.idx_pct > 0.5) & (te_df.breadth > 0.55)]
        for day, g in sub.groupby("signal_date"):
            g = g.sort_values("lgbm", ascending=False).head(1)
            if g.empty: continue
            r = g.iloc[0]
            sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                             "amount_yuan": float(r.get("amount_yuan") or 0)}]

    out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                               per_theme=1, stop_pct=0.0, exit_mode="open"))
    rows = []
    for t in out["trades"]:
        ed, xd = str(t.get("entry_date")), str(t.get("exit_date"))
        code = t.get("code")
        # simulate 口径：用成交价
        ex_sim = float(t["exit_price"])/float(t["entry_price"]) - 1 - (idxopen[xd]/idxopen[ed]-1)
        # 自建口径：用 (sig_day, code) 重算
        sd = str(t.get("signal_date") or "")
        ex_mine = ex1sig(sd, code) if sd else np.nan
        rows.append({"code": code, "sig": sd, "entry": ed, "exit": xd,
                     "ex_sim": ex_sim, "ex_mine": ex_mine})
    d = pd.DataFrame(rows)
    print("trades:", len(d), "signals:", len(sig))
    print("win(sim) %.1f%%  win(mine) %.1f%%" % ((d.ex_sim > 0).mean()*100, (d.ex_mine.fillna(0) > 0).mean()*100))
    print("mean diff(sim-mine) %.4f" % (d.ex_sim - d.ex_mine).mean())
    print(d.head(8).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
