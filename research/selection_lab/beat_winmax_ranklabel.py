#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 9: 筹码(cyq_perf) + 两融(margin_detail) 新信息源。

同一协议/过滤（score>0 & idx>0.5 & breadth>0.55 & seed 7/11/23），
只加特征：获利盘 winner_rate、价格相对均价 cyq_dev、筹码集中度 cyq_conc、
融资买入占成交额 rz_ratio、融资余额占流通市值 rz_mv。

输出：research/selection_lab/beat_winmax_ranklabel.json
"""
from __future__ import annotations

import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_alt.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def load_panel(name):
    best = None
    for p in (ROOT / "data" / "alt").glob(name + "_*.pkl"):
        m = re.fullmatch(name + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    obj = pickle.loads(ROWS.read_bytes())
    days = list(obj["days"])
    di = {d: i for i, d in enumerate(days)}
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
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

    cyq = load_panel("cyq")
    mar = load_panel("margin")
    print(f"[panels] cyq {len(cyq)} 天, margin {len(mar)} 天")

    def feat(sd, code):
        q = (mkt.get(sd) or {}).get(code) or {}
        close = float(q.get("close") or 0)
        amt = float(q.get("amount") or 0) * 1000.0
        circ = float(q.get("circ_mv") or 0) * 10000.0
        c = (cyq.get(sd) or {}).get(code) or {}
        m = (mar.get(sd) or {}).get(code) or {}
        win = c.get("winner_rate")
        c50 = c.get("cost_50pct")
        c85 = c.get("cost_85pct")
        c15 = c.get("cost_15pct")
        cyq_dev = (close / c50 - 1) if (c50 and close) else np.nan
        cyq_conc = ((c85 - c15) / c50) if (c85 and c15 and c50) else np.nan
        rzmre = m.get("rzmre")
        rzye = m.get("rzye")
        rz_ratio = (rzmre / amt) if (rzmre and amt) else np.nan
        rz_mv = (rzye / circ) if (rzye and circ) else np.nan
        return (float(win) if win is not None else np.nan, cyq_dev, cyq_conc, rz_ratio, rz_mv)

    fv = [feat(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    for i, name in enumerate(("cyq_win", "cyq_dev", "cyq_conc", "rz_ratio", "rz_mv")):
        df[name] = [x[i] for x in fv]
    print("[coverage]", {n: round(float(df[n].notna().mean()) * 100, 1) for n in
                         ("cyq_win", "cyq_dev", "cyq_conc", "rz_ratio", "rz_mv")})

    V3 = ["pct", "vr", "turnover"]
    V6 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "turnover"]
    V8 = [c for c in V5 if c not in ("gap", "regime_up", "regime_down", "rel_pct", "close_pos")]
    results = []
    for tag, feats in (("V5", V5), ("V5_rank_label", V5), ("V6_rank_label", V6)):
        for seed in (7, 11, 23):
            pieces = []
            for fname, tr_end, ts, te in FOLDS:
                tr = df[(df.signal_date <= tr_end) & df.ex1.notna()].copy()
                if "rank_label" in tag:
                    tr["y"] = tr.groupby("signal_date")["ex1"].rank(pct=True)
                else:
                    tr["y"] = tr["ex1"]
                te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
                m.fit(tr[feats].astype(float).values, tr["y"].astype(float).values)
                te_df["score"] = m.predict(te_df[feats].astype(float).values)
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
            out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000,
                                                       max_positions=1, per_theme=1,
                                                       stop_pct=0.0, exit_mode="open"))
            rows = []
            for tr_ in out["trades"]:
                ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
                ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
                rows.append((str(tr_.get("signal_date")), ex))
            ex = np.array([r[1] for r in rows])
            results.append({"model": tag, "seed": seed, "n": len(ex),
                            "ex_win": round(float((ex > 0).mean() * 100), 1),
                            "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2)})
            print(f"{tag:14s} s{seed:<3d} n={len(ex):3d} ex_win={results[-1]['ex_win']:5.1f}%")

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
